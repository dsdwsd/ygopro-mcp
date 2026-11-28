/**
 * ygopro-mcp — YGOPro / YGOPro2 Pure-Protocol Duel Engine & MCP Bridge for Pi
 *
 * Features:
 *   - Lazy-loaded persistent stdio MCP child process (`mcp_server.py`).
 *   - Sliding-window snapshot pruning via `context` hook: keeps ONLY the latest
 *     duel snapshot in full and replaces older snapshots with 1-line summaries
 *     to avoid context bloat and turn timeouts.
 *   - Defaults `YGO_COMPACT_STATE=1` (overridable via env or `ygo_configure`).
 *
 * Commands:
 *   /ygopro status   Show MCP child process & data directory status
 *   /ygopro restart  Restart ygopro-mcp child process
 *   /ygopro stop     Stop ygopro-mcp child process and disconnect
 */

import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { StringEnum } from "@earendil-works/pi-ai";
import { Type } from "typebox";
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as readline from "node:readline";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = process.env.YGOPRO_MCP_DIR || path.resolve(__dirname, "../..");
const MCP_SERVER_SCRIPT = path.join(REPO_ROOT, "mcp_server.py");
const LOCAL_YGOPRO2_DIR = "D:/MyCardLibrary/ygopro2";
const BUNDLED_DATA_DIR = path.join(REPO_ROOT, "data");
const MAX_OUTPUT_CHARS = 30000;

const YGO_TOOLS = [
	"ygo_list_decks",
	"ygo_check_deck",
	"ygo_search_cards",
	"ygo_top_archetypes",
	"ygo_import_online_deck",
	"ygo_connect",
	"ygo_lobby_action",
	"ygo_get_state",
	"ygo_wait_for_prompt",
	"ygo_act",
	"ygo_act_batch",
	"ygo_configure",
	"ygo_chat",
	"ygo_surrender",
	"ygo_list_replays",
	"ygo_parse_replay",
	"ygo_save_replay",
	"ygo_disconnect",
] as const;

const YGO_SNAPSHOT_TOOLS = new Set<string>([
	"ygo_connect",
	"ygo_lobby_action",
	"ygo_get_state",
	"ygo_wait_for_prompt",
	"ygo_act",
	"ygo_act_batch",
	"ygo_surrender",
]);

type YgoToolName = (typeof YGO_TOOLS)[number];

interface PendingRpc {
	resolve: (val: unknown) => void;
	reject: (err: Error) => void;
	timer: ReturnType<typeof setTimeout>;
}

function resolveDataDir(): string {
	if (process.env.YGO_DATA_DIR && existsSync(process.env.YGO_DATA_DIR)) {
		return process.env.YGO_DATA_DIR;
	}
	if (existsSync(`${LOCAL_YGOPRO2_DIR}/cdb/cards.cdb`)) {
		return LOCAL_YGOPRO2_DIR;
	}
	return BUNDLED_DATA_DIR;
}

class YgoMcpStdioClient {
	private proc: ChildProcessWithoutNullStreams | null = null;
	private rl: readline.Interface | null = null;
	private nextId = 1;
	private pending = new Map<number, PendingRpc>();
	private initPromise: Promise<void> | null = null;
	private stderrTail: string[] = [];
	public activeDataDir = resolveDataDir();

	public isRunning(): boolean {
		return this.proc !== null && this.proc.exitCode === null && !this.proc.killed;
	}

	public async ensureStarted(): Promise<void> {
		if (this.isRunning() && this.initPromise) {
			return this.initPromise;
		}
		this.stop();
		this.activeDataDir = resolveDataDir();

		const child = spawn("python", ["-u", MCP_SERVER_SCRIPT], {
			cwd: REPO_ROOT,
			env: {
				...process.env,
				PYTHONIOENCODING: "utf-8",
				PYTHONUTF8: "1",
				YGO_DATA_DIR: this.activeDataDir,
				YGO_COMPACT_STATE: process.env.YGO_COMPACT_STATE ?? "1",
			},
			stdio: ["pipe", "pipe", "pipe"],
			windowsHide: true,
		});

		this.proc = child;
		this.stderrTail = [];

		child.stderr.setEncoding("utf8");
		child.stderr.on("data", (chunk: string) => {
			for (const line of chunk.split(/\r?\n/)) {
				if (line.trim()) {
					this.stderrTail.push(line.trim());
					if (this.stderrTail.length > 20) this.stderrTail.shift();
				}
			}
		});

		const rl = readline.createInterface({ input: child.stdout, crlfDelay: Infinity });
		this.rl = rl;

		rl.on("line", (line: string) => {
			const trimmed = line.trim();
			if (!trimmed || !trimmed.startsWith("{")) return;
			try {
				const msg = JSON.parse(trimmed) as {
					id?: number;
					result?: unknown;
					error?: { code?: number; message?: string };
				};
				if (typeof msg.id === "number") {
					const entry = this.pending.get(msg.id);
					if (entry) {
						clearTimeout(entry.timer);
						this.pending.delete(msg.id);
						if (msg.error) {
							entry.reject(new Error(msg.error.message || JSON.stringify(msg.error)));
						} else {
							entry.resolve(msg.result);
						}
					}
				}
			} catch {
				// Ignore non-JSON lines if any
			}
		});

		const rejectAll = (reason: string) => {
			for (const [, entry] of this.pending) {
				clearTimeout(entry.timer);
				entry.reject(new Error(reason));
			}
			this.pending.clear();
		};

		child.on("error", (err) => {
			rejectAll(`ygopro-mcp process error: ${err.message}`);
			this.proc = null;
			this.initPromise = null;
		});

		child.on("exit", (code, signal) => {
			const tail = this.stderrTail.length ? ` | stderr: ${this.stderrTail.join(" ; ")}` : "";
			rejectAll(`ygopro-mcp exited (code=${code}, signal=${signal})${tail}`);
			this.proc = null;
			this.initPromise = null;
		});

		this.initPromise = (async () => {
			await this.sendRpc(
				"initialize",
				{
					protocolVersion: "2024-11-05",
					capabilities: {},
					clientInfo: { name: "pi-ygopro-mcp", version: "1.1.0" },
				},
				15000,
			);
			this.sendNotification("notifications/initialized", {});
		})();

		return this.initPromise;
	}

	private sendNotification(method: string, params: Record<string, unknown>): void {
		if (!this.proc || !this.isRunning()) return;
		const payload = JSON.stringify({ jsonrpc: "2.0", method, params }) + "\n";
		this.proc.stdin.write(payload, "utf8");
	}

	private sendRpc(
		method: string,
		params: Record<string, unknown>,
		timeoutMs: number,
		signal?: AbortSignal,
	): Promise<unknown> {
		return new Promise((resolve, reject) => {
			if (!this.proc || !this.isRunning()) {
				reject(new Error("ygopro-mcp process is not running."));
				return;
			}
			if (signal?.aborted) {
				reject(new Error("Operation aborted."));
				return;
			}

			const id = this.nextId++;
			const clampedMs = Math.max(2000, Math.min(timeoutMs, 130000));

			const onAbort = () => {
				const entry = this.pending.get(id);
				if (entry) {
					clearTimeout(entry.timer);
					this.pending.delete(id);
				}
				reject(new Error("ygopro_mcp tool call cancelled by user."));
			};

			const timer = setTimeout(() => {
				signal?.removeEventListener("abort", onAbort);
				this.pending.delete(id);
				reject(new Error(`ygopro-mcp RPC '${method}' timed out after ${Math.round(clampedMs / 1000)}s.`));
			}, clampedMs);

			if (signal) {
				signal.addEventListener("abort", onAbort, { once: true });
			}

			this.pending.set(id, {
				resolve: (val) => {
					signal?.removeEventListener("abort", onAbort);
					resolve(val);
				},
				reject: (err) => {
					signal?.removeEventListener("abort", onAbort);
					reject(err);
				},
				timer,
			});

			const line = JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n";
			this.proc.stdin.write(line, "utf8", (err) => {
				if (err) {
					clearTimeout(timer);
					signal?.removeEventListener("abort", onAbort);
					this.pending.delete(id);
					reject(err);
				}
			});
		});
	}

	public async callTool(
		name: YgoToolName,
		args: Record<string, unknown>,
		timeoutMs: number,
		signal?: AbortSignal,
	): Promise<{ text: string; isError: boolean }> {
		await this.ensureStarted();
		const res = (await this.sendRpc(
			"tools/call",
			{ name, arguments: args },
			timeoutMs,
			signal,
		)) as {
			content?: Array<{ type?: string; text?: string }>;
			isError?: boolean;
		};

		const rawText =
			res?.content
				?.map((c) => c.text ?? "")
				.filter(Boolean)
				.join("\n") || JSON.stringify(res ?? {});
		return {
			text: rawText.length > MAX_OUTPUT_CHARS ? rawText.slice(0, MAX_OUTPUT_CHARS) + "\n...[truncated]" : rawText,
			isError: Boolean(res?.isError),
		};
	}

	public stop(): void {
		if (this.rl) {
			try {
				this.rl.close();
			} catch {
				// ignore
			}
			this.rl = null;
		}
		const p = this.proc;
		this.proc = null;
		this.initPromise = null;
		for (const [, entry] of this.pending) {
			clearTimeout(entry.timer);
			entry.reject(new Error("ygopro-mcp stopped."));
		}
		this.pending.clear();
		if (p) {
			try {
				p.stdin.write(
					JSON.stringify({
						jsonrpc: "2.0",
						id: 999999,
						method: "tools/call",
						params: { name: "ygo_disconnect", arguments: {} },
					}) + "\n",
				);
				p.stdin.end();
			} catch {
				// ignore
			}
			try {
				p.kill();
			} catch {
				// ignore
			}
		}
	}
}

function stripAtPrefix(p: string | undefined): string | undefined {
	if (typeof p !== "string") return undefined;
	return p.startsWith("@") ? p.slice(1) : p;
}

function extractMessageText(content: unknown): string {
	if (!Array.isArray(content)) return "";
	return content
		.map((part) => {
			if (part && typeof part === "object" && (part as { type?: unknown }).type === "text") {
				const txt = (part as { text?: unknown }).text;
				return typeof txt === "string" ? txt : "";
			}
			return "";
		})
		.filter(Boolean)
		.join("\n");
}

function isDuelSnapshotMessage(msg: Record<string, unknown>): boolean {
	if (msg.role !== "toolResult" || msg.toolName !== "ygopro_mcp" || msg.isError === true) {
		return false;
	}
	const details = msg.details as Record<string, unknown> | undefined;
	if (details && typeof details.isSnapshot === "boolean") {
		return details.isSnapshot;
	}
	if (details && typeof details.tool === "string") {
		return YGO_SNAPSHOT_TOOLS.has(details.tool);
	}
	const text = extractMessageText(msg.content);
	if (text.startsWith("[Pruned old ygopro_mcp snapshot")) {
		return true;
	}
	return text.includes('"duel"') && (text.includes('"pending_prompt"') || text.includes('"stage"'));
}

function summarizePrunedSnapshot(text: string, toolName?: unknown): string {
	if (text.startsWith("[Pruned old ygopro_mcp snapshot")) {
		return text;
	}
	const toolLabel = typeof toolName === "string" ? toolName : "ygopro_mcp";
	try {
		const parsed = JSON.parse(text) as {
			stage?: string;
			duel?: {
				turn?: number;
				turn_player?: string;
				phase?: string;
				lp?: { me?: number; opponent?: number };
				win_info?: { outcome?: string; reason?: string } | null;
			};
			pending_prompt?: { prompt_type?: string } | null;
		};
		const parts: string[] = [];
		if (parsed.duel?.turn !== undefined) {
			parts.push(`Turn ${parsed.duel.turn}${parsed.duel.turn_player ? `(${parsed.duel.turn_player})` : ""}`);
		}
		if (parsed.duel?.phase) parts.push(parsed.duel.phase);
		if (parsed.duel?.lp) parts.push(`LP ${parsed.duel.lp.me ?? "?"}/${parsed.duel.lp.opponent ?? "?"}`);
		if (parsed.pending_prompt?.prompt_type) parts.push(`prompt=${parsed.pending_prompt.prompt_type}`);
		if (parsed.duel?.win_info?.outcome) parts.push(`win=${parsed.duel.win_info.outcome}`);
		if (!parts.length && parsed.stage) parts.push(`stage=${parsed.stage}`);
		const summary = parts.length ? `: ${parts.join(" | ")}` : "";
		return `[Pruned old ygopro_mcp snapshot (${toolLabel})${summary} — superseded by latest snapshot]`;
	} catch {
		const turnMatch = text.match(/"turn":\s*(\d+)/);
		const phaseMatch = text.match(/"phase":\s*"([^"]+)"/);
		const promptMatch = text.match(/"prompt_type":\s*"([^"]+)"/);
		const bits = [
			turnMatch ? `Turn ${turnMatch[1]}` : "",
			phaseMatch ? phaseMatch[1] : "",
			promptMatch ? `prompt=${promptMatch[1]}` : "",
		].filter(Boolean);
		const summary = bits.length ? `: ${bits.join(" | ")}` : "";
		return `[Pruned old ygopro_mcp snapshot (${toolLabel})${summary} — superseded by latest snapshot]`;
	}
}

interface DuelTurnRecord {
	turn: number;
	phase: string;
	lp: string;
	lingering?: unknown;
}

interface DuelJournal {
	gameNumber: number;
	usedLatestOnlyMode: boolean;
	reconciled: boolean;
	seenEventIds: Set<number>;
	timeline: Array<{ id: number; turn: number; kind: string; summary: string }>;
	turnSnapshots: Map<number, DuelTurnRecord>;
}

const NOISE_EVENT_KINDS = new Set(["waiting", "prompt", "shuffle_hand", "shuffle_deck", "confirm_decktop"]);

function createDuelJournal(gameNumber: number, pruneOn: boolean): DuelJournal {
	return {
		gameNumber,
		usedLatestOnlyMode: pruneOn,
		reconciled: false,
		seenEventIds: new Set<number>(),
		timeline: [],
		turnSnapshots: new Map<number, DuelTurnRecord>(),
	};
}

export default function ygoproMcpExtension(pi: ExtensionAPI) {
	const mcp = new YgoMcpStdioClient();
	let pruneOldSnapshots = process.env.YGO_KEEP_ALL_SNAPSHOTS !== "1";
	let autoReconcile = process.env.YGO_AUTO_RECONCILE !== "0";
	let duelJournal: DuelJournal | null = null;

	pi.on("session_shutdown", () => {
		mcp.stop();
	});

	// Sliding-window snapshot pruning: default on (keep only the latest snapshot), toggleable to keep full history.
	pi.on("context", (event) => {
		if (!pruneOldSnapshots) {
			return;
		}
		if (duelJournal) {
			duelJournal.usedLatestOnlyMode = true;
		}
		const messages = event.messages as Array<Record<string, unknown>>;
		let lastSnapshotIdx = -1;
		for (let i = messages.length - 1; i >= 0; i--) {
			if (isDuelSnapshotMessage(messages[i])) {
				lastSnapshotIdx = i;
				break;
			}
		}
		if (lastSnapshotIdx <= 0) {
			return;
		}
		let modified = false;
		const nextMessages = messages.map((msg, idx) => {
			if (idx >= lastSnapshotIdx || !isDuelSnapshotMessage(msg)) {
				return msg;
			}
			const rawText = extractMessageText(msg.content);
			if (rawText.startsWith("[Pruned old ygopro_mcp snapshot")) {
				return msg;
			}
			modified = true;
			const details = msg.details as Record<string, unknown> | undefined;
			return {
				...msg,
				content: [{ type: "text", text: summarizePrunedSnapshot(rawText, details?.tool) }],
			};
		});
		if (modified) {
			return { messages: nextMessages as typeof event.messages };
		}
	});

	pi.registerCommand("ygopro", {
		description: "Manage ygopro-mcp service, snapshot memory & auto-reconcile (status | restart | stop | memory latest|full | prune on|off | reconcile on|off)",
		handler: async (args, ctx) => {
			const sub = (args || "status").trim().toLowerCase();
			if (sub === "stop") {
				mcp.stop();
				duelJournal = null;
				ctx.ui.notify("ygopro-mcp stopped and disconnected.", "info");
				return;
			}
			if (sub === "restart") {
				mcp.stop();
				duelJournal = null;
				await mcp.ensureStarted();
				ctx.ui.notify(`ygopro-mcp restarted (dataDir: ${mcp.activeDataDir})`, "info");
				return;
			}
			if (sub === "memory full" || sub === "prune off" || sub === "full") {
				pruneOldSnapshots = false;
				ctx.ui.notify("ygopro-mcp switched to FULL memory mode (keeps all historical snapshots).", "info");
				return;
			}
			if (sub === "memory latest" || sub === "prune on" || sub === "latest") {
				pruneOldSnapshots = true;
				if (duelJournal) duelJournal.usedLatestOnlyMode = true;
				ctx.ui.notify("ygopro-mcp switched to LATEST snapshot mode (default; prunes older snapshots).", "info");
				return;
			}
			if (sub === "reconcile on") {
				autoReconcile = true;
				ctx.ui.notify("ygopro-mcp auto-reconcile enabled.", "info");
				return;
			}
			if (sub === "reconcile off") {
				autoReconcile = false;
				ctx.ui.notify("ygopro-mcp auto-reconcile disabled.", "info");
				return;
			}
			const running = mcp.isRunning();
			const memMode = pruneOldSnapshots ? "latest-only (default)" : "full-history";
			const recMode = autoReconcile ? "on (default)" : "off";
			ctx.ui.notify(
				`ygopro-mcp status: ${running ? "running (stdio connected)" : "idle (auto-starts on first call)"} | memory: ${memMode} | reconcile: ${recMode} | dataDir: ${resolveDataDir()}`,
				"info",
			);
		},
	});

	pi.registerTool({
		name: "ygopro_mcp",
		label: "YGOPro MCP",
		description:
			"Invoke YGOPro / YGOPro2 duel protocol & deck engine (ygopro-mcp): connect to servers, inspect board state, execute single/batch actions, surrender safely, record/decode .yrp replays, validate banlists, and import meta decks from ygoprodeck.com.",
		promptSnippet:
			"YGOPro/YGOPro2 duel client, card search, banlist checker, .yrp replay parser, and YGOPRODeck meta importer",
		promptGuidelines: [
			"Use ygopro_mcp when asked to play Yu-Gi-Oh! (YGOPro/YGOPro2), search cards, check banlists, parse/save .yrp replays, or import meta decks from ygoprodeck.",
			"Pass action_json for ygo_act and actions_json for ygo_act_batch to minimize round-trip latency.",
			"When a duel ends under latest-only mode and returns [AUTO-RECONCILE CHECK], compare the full duel timeline against lingering_effects; if any discrepancy is found or reconcile_report.ok is false, fix D:/ygopro-mcp/ygopro_core/duel_state.py, add regression tests, verify, and push.",
		],
		parameters: Type.Object({
			tool: StringEnum(YGO_TOOLS, {
				description: "Target ygopro-mcp tool name (one of the 18 ygo_* tools)",
			}),
			action_json: Type.Optional(Type.String({ description: "JSON object for ygo_act action" })),
			actions_json: Type.Optional(Type.String({ description: "JSON array of action objects for ygo_act_batch" })),
			args_json: Type.Optional(Type.String({ description: "Additional JSON parameters merged into MCP args" })),
			host: Type.Optional(Type.String()),
			port: Type.Optional(Type.Integer()),
			player_name: Type.Optional(Type.String()),
			password: Type.Optional(Type.String()),
			deck_name_or_path: Type.Optional(Type.String()),
			deck_name: Type.Optional(Type.String()),
			lobby_action: Type.Optional(
				StringEnum(["ready", "not_ready", "to_duelist", "to_observer", "start", "kick", "update_deck"] as const),
			),
			kick_slot: Type.Optional(Type.Integer()),
			auto_ready: Type.Optional(Type.Boolean()),
			auto_start: Type.Optional(Type.Boolean()),
			wait_for_duel: Type.Optional(Type.Boolean()),
			banlist: Type.Optional(Type.String()),
			check_banlist: Type.Optional(Type.String()),
			query: Type.Optional(Type.String()),
			card_type: Type.Optional(Type.String()),
			attribute: Type.Optional(Type.String()),
			race: Type.Optional(Type.String()),
			level: Type.Optional(Type.Integer()),
			limit: Type.Optional(Type.Integer()),
			archetype: Type.Optional(Type.String()),
			format: Type.Optional(Type.String()),
			placement: Type.Optional(Type.String()),
			tier: Type.Optional(Type.String()),
			timeframe: Type.Optional(Type.String()),
			only_with_decklist: Type.Optional(Type.Boolean()),
			deck_url_or_slug: Type.Optional(Type.String()),
			deck_index: Type.Optional(Type.Integer()),
			save_deck_name: Type.Optional(Type.String()),
			save_to_local: Type.Optional(Type.Boolean()),
			since_event_id: Type.Optional(Type.Integer()),
			include_desc: Type.Optional(Type.Boolean()),
			compact: Type.Optional(Type.Boolean()),
			compact_state: Type.Optional(Type.Boolean()),
			keep_all_snapshots: Type.Optional(Type.Boolean({ description: "ygo_configure memory mode: false=latest snapshot only (default), true=keep full snapshot history" })),
			wait: Type.Optional(Type.Boolean()),
			stop_on_opponent_chain: Type.Optional(Type.Boolean()),
			wait_after: Type.Optional(Type.Boolean()),
			timeout_sec: Type.Optional(Type.Number()),
			step_timeout_sec: Type.Optional(Type.Number()),
			text: Type.Optional(Type.String()),
			save_replay_name: Type.Optional(Type.String()),
			forfeit_match: Type.Optional(Type.Boolean()),
			replay_name_or_path: Type.Optional(Type.String()),
			filename: Type.Optional(Type.String()),
			game_index: Type.Optional(Type.Integer()),
			include_responses: Type.Optional(Type.Boolean()),
			include_card_desc: Type.Optional(Type.Boolean()),
			export_deck_player: Type.Optional(Type.Integer()),
			auto_trivial: Type.Optional(Type.Boolean()),
			auto_random_rps: Type.Optional(Type.Boolean()),
			auto_select_tp: Type.Optional(Type.Boolean()),
			auto_rps: Type.Optional(Type.Boolean()),
			auto_pass_chain: Type.Optional(Type.Boolean()),
			auto_forced_chain: Type.Optional(Type.Boolean()),
			auto_save_replay: Type.Optional(Type.Boolean()),
			auto_reconcile: Type.Optional(Type.Boolean({ description: "Default true: auto-reconcile full duel history on duel end when latest-only mode was used." })),
		}),
		prepareArguments(rawArgs) {
			if (!rawArgs || typeof rawArgs !== "object") return rawArgs;
			const input = { ...(rawArgs as Record<string, unknown>) };
			if (typeof input.tool === "string" && !input.tool.startsWith("ygo_")) {
				const candidate = `ygo_${input.tool}`;
				if ((YGO_TOOLS as readonly string[]).includes(candidate)) {
					input.tool = candidate;
				}
			}
			return input;
		},
		async execute(_toolCallId, params, signal, onUpdate) {
			const toolName = params.tool as YgoToolName;
			const mcpArgs: Record<string, unknown> = {};

			if (params.args_json) {
				let parsedExtra: unknown;
				try {
					parsedExtra = JSON.parse(params.args_json);
				} catch (err) {
					throw new Error(`Invalid args_json: ${(err as Error).message}`);
				}
				if (parsedExtra && typeof parsedExtra === "object" && !Array.isArray(parsedExtra)) {
					Object.assign(mcpArgs, parsedExtra as Record<string, unknown>);
				} else if (Array.isArray(parsedExtra) && toolName === "ygo_act_batch") {
					mcpArgs.actions = parsedExtra;
				}
			}

			if (params.action_json !== undefined) {
				let parsedAction: unknown;
				try {
					parsedAction = JSON.parse(params.action_json);
				} catch (err) {
					throw new Error(`Invalid action_json: ${(err as Error).message}`);
				}
				if (
					parsedAction &&
					typeof parsedAction === "object" &&
					!Array.isArray(parsedAction) &&
					"action" in (parsedAction as Record<string, unknown>) &&
					typeof (parsedAction as Record<string, unknown>).action === "object" &&
					(parsedAction as Record<string, unknown>).action !== null
				) {
					Object.assign(mcpArgs, parsedAction as Record<string, unknown>);
				} else {
					mcpArgs.action = parsedAction;
				}
			} else if (
				toolName === "ygo_act" &&
				mcpArgs.action !== undefined &&
				typeof mcpArgs.action === "string"
			) {
				const copy = { ...mcpArgs };
				const waitVal = copy.wait;
				const timeoutVal = copy.timeout_sec;
				delete copy.wait;
				delete copy.timeout_sec;
				for (const k of Object.keys(mcpArgs)) delete mcpArgs[k];
				mcpArgs.action = copy;
				if (waitVal !== undefined) mcpArgs.wait = waitVal;
				if (timeoutVal !== undefined) mcpArgs.timeout_sec = timeoutVal;
			}

			if (params.actions_json !== undefined) {
				let parsedActions: unknown;
				try {
					parsedActions = JSON.parse(params.actions_json);
				} catch (err) {
					throw new Error(`Invalid actions_json: ${(err as Error).message}`);
				}
				if (Array.isArray(parsedActions)) {
					mcpArgs.actions = parsedActions;
				} else if (
					parsedActions &&
					typeof parsedActions === "object" &&
					Array.isArray((parsedActions as Record<string, unknown>).actions)
				) {
					Object.assign(mcpArgs, parsedActions as Record<string, unknown>);
				} else {
					throw new Error("actions_json must be a JSON array of action objects.");
				}
			}

			const skipKeys = new Set(["tool", "args_json", "action_json", "actions_json", "lobby_action", "keep_all_snapshots"]);
			for (const [k, v] of Object.entries(params)) {
				if (v === undefined || skipKeys.has(k)) continue;
				if (k === "deck_name_or_path" || k === "replay_name_or_path" || k === "filename") {
					mcpArgs[k] = stripAtPrefix(v as string);
				} else {
					mcpArgs[k] = v;
				}
			}

			if (toolName === "ygo_lobby_action" && params.lobby_action && mcpArgs.action === undefined) {
				mcpArgs.action = params.lobby_action;
			}

			let updatedKeepAll: boolean | undefined;
			if (params.keep_all_snapshots !== undefined) {
				pruneOldSnapshots = !params.keep_all_snapshots;
				updatedKeepAll = !pruneOldSnapshots;
			} else if (typeof mcpArgs.keep_all_snapshots === "boolean") {
				pruneOldSnapshots = !mcpArgs.keep_all_snapshots;
				updatedKeepAll = !pruneOldSnapshots;
				delete mcpArgs.keep_all_snapshots;
			}

			if (toolName === "ygo_configure" && updatedKeepAll !== undefined && Object.keys(mcpArgs).length === 0) {
				return {
					content: [{ type: "text", text: JSON.stringify({ keep_all_snapshots: updatedKeepAll }) }],
					details: {
						tool: toolName,
						dataDir: mcp.activeDataDir,
						isSnapshot: false,
					},
				};
			}

			onUpdate?.({
				content: [{ type: "text", text: `Calling ${toolName}...` }],
				details: { tool: toolName },
			});

			const userTimeoutSec = Number(mcpArgs.timeout_sec ?? mcpArgs.step_timeout_sec ?? 30);
			const rpcTimeoutMs = Math.max(15000, Math.min((userTimeoutSec + 15) * 1000, 130000));

			if (toolName === "ygo_configure") {
				if (typeof mcpArgs.auto_reconcile === "boolean") {
					autoReconcile = mcpArgs.auto_reconcile;
				}
			}

			if (toolName === "ygo_connect" || toolName === "ygo_disconnect") {
				duelJournal = null;
			}

			const { text, isError } = await mcp.callTool(toolName, mcpArgs, rpcTimeoutMs, signal);
			if (isError) {
				throw new Error(text);
			}

			let outText = text;
			if (toolName === "ygo_configure") {
				try {
					const parsed = JSON.parse(text) as Record<string, unknown>;
					parsed.keep_all_snapshots = !pruneOldSnapshots;
					parsed.auto_reconcile = autoReconcile;
					outText = JSON.stringify(parsed);
				} catch {
					// keep raw text
				}
			} else if (YGO_SNAPSHOT_TOOLS.has(toolName)) {
				try {
					const snap = JSON.parse(text) as {
						stage?: string;
						duel?: {
							match_score?: { game_number?: number };
							turn?: number;
							phase?: string;
							lp?: { me?: number; opponent?: number };
							win_info?: { outcome?: string; reason?: string } | null;
							lingering_effects?: unknown;
						};
						events?: Array<{ id?: number; kind?: string; summary?: string }>;
						reconcile_report?: { ok?: boolean; checked_cards?: number; anomaly_count?: number; anomalies?: unknown[] };
					};
					const gnum = Number(snap.duel?.match_score?.game_number ?? 0);
					if (!duelJournal || (gnum > 0 && duelJournal.gameNumber !== gnum)) {
						duelJournal = createDuelJournal(gnum, pruneOldSnapshots);
					}
					if (pruneOldSnapshots) {
						duelJournal.usedLatestOnlyMode = true;
					}
					const turn = Number(snap.duel?.turn ?? 0);
					if (Array.isArray(snap.events)) {
						for (const ev of snap.events) {
							const eid = Number(ev.id ?? 0);
							if (eid > 0 && duelJournal.seenEventIds.has(eid)) continue;
							if (eid > 0) duelJournal.seenEventIds.add(eid);
							const kind = String(ev.kind ?? "");
							if (NOISE_EVENT_KINDS.has(kind)) continue;
							duelJournal.timeline.push({
								id: eid,
								turn,
								kind,
								summary: String(ev.summary ?? ""),
							});
						}
					}
					if (turn > 0) {
						duelJournal.turnSnapshots.set(turn, {
							turn,
							phase: String(snap.duel?.phase ?? ""),
							lp: `${snap.duel?.lp?.me ?? "?"}/${snap.duel?.lp?.opponent ?? "?"}`,
							lingering: snap.duel?.lingering_effects ?? {},
						});
					}

					const isDuelDone = Boolean(snap.duel?.win_info) || snap.stage === "ended";
					if (isDuelDone && autoReconcile && duelJournal.usedLatestOnlyMode && !duelJournal.reconciled) {
						duelJournal.reconciled = true;
						const mergedTurns = Array.from(duelJournal.turnSnapshots.values()).sort((a, b) => a.turn - b.turn);
						const mergedTimeline = duelJournal.timeline.slice(-160);
						const auditReport = snap.reconcile_report;
						const statusLine = auditReport
							? `server_audit_ok=${Boolean(auditReport.ok)}, checked_cards=${auditReport.checked_cards ?? 0}, anomalies=${auditReport.anomaly_count ?? 0}`
							: "server_audit=unavailable";
						const actionPrompt =
							auditReport && auditReport.ok === false
								? "Discrepancies found (reconcile_report.ok=false)! Fix D:/ygopro-mcp/ygopro_core/duel_state.py (or extension), add regression tests to test_protocol_and_mcp.py, run tests, and push."
								: "Compare the full duel timeline and per-turn lingering_effects above against latest-only mode; if consistent, confirm briefly; if any discrepancy is found, fix the code, add tests, and push.";

						const reconcileBlock = [
							"",
							`[AUTO-RECONCILE CHECK (Latest-Only Mode Used) | ${statusLine}]`,
							JSON.stringify({
								full_duel_timeline: mergedTimeline,
								per_turn_lingering_snapshots: mergedTurns,
								server_reconcile_report: auditReport ?? null,
							}),
							actionPrompt,
						].join("\n");
						outText = `${outText}\n${reconcileBlock}`;
						if (outText.length > MAX_OUTPUT_CHARS) {
							outText = outText.slice(0, MAX_OUTPUT_CHARS) + "\n...[truncated]";
						}
					}
				} catch {
					// keep raw text
				}
			}

			return {
				content: [{ type: "text", text: outText }],
				details: {
					tool: toolName,
					dataDir: mcp.activeDataDir,
					isSnapshot: YGO_SNAPSHOT_TOOLS.has(toolName) && !isError,
				},
			};
		},
	});
}
