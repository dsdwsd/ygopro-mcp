from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

# Ensure UTF-8 stdio
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ygopro_core import (
    CardDatabase,
    YgoProClient,
    fetch_archetype_decks,
    fetch_top_archetypes,
    import_popular_tournament_deck,
)

_BUNDLED_DATA = Path(__file__).resolve().parent / "data"
if os.environ.get("YGO_DATA_DIR"):
    DEFAULT_YGO_DIR = os.environ["YGO_DATA_DIR"]
else:
    DEFAULT_YGO_DIR = str(_BUNDLED_DATA)


class YgoMcpServer:
    def __init__(self, data_dir: str = DEFAULT_YGO_DIR):
        self.data_dir = Path(data_dir)
        self.db = CardDatabase(self.data_dir)
        self.db.load()
        self.client = YgoProClient(self.db)

    def tool_definitions(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "ygo_list_decks",
                "description": "List available .ydk decks in the YGOPro deck directory, or inspect a specific deck's cards.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "deck_name": {
                            "type": "string",
                            "description": "Optional deck name or .ydk path to inspect card list.",
                        }
                    },
                },
            },
            {
                "name": "ygo_check_deck",
                "description": "Validate a .ydk deck or raw deck_dict against lflist.conf banlists and standard deck size rules (Main 40-60, Extra <=15, Side <=15).",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "deck_name_or_path": {"type": "string", "description": "Deck stem name in deck/ or full .ydk path."},
                        "deck_dict": {
                            "type": "object",
                            "properties": {
                                "main": {"type": "array", "items": {"type": "integer"}},
                                "extra": {"type": "array", "items": {"type": "integer"}},
                                "side": {"type": "array", "items": {"type": "integer"}},
                            },
                        },
                        "banlist": {"type": "string", "description": "Optional banlist name/substring from lflist.conf (defaults to latest/first banlist)."},
                    },
                },
            },
            {
                "name": "ygo_search_cards",
                "description": "Search cards.cdb + expansions by name/text/id/type/attribute/race/level, or filter by AnnounceCard opcodes.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Card name, ID, setname, or effect text substring."},
                        "card_type": {"type": "string", "description": "Filter type e.g. Monster, Spell, Trap, Synchro, Xyz, Link, Tuner."},
                        "attribute": {"type": "string", "description": "Filter attribute e.g. LIGHT, DARK, FIRE, WATER, EARTH, WIND."},
                        "race": {"type": "string", "description": "Filter monster type e.g. Dragon, Spellcaster, Warrior, Cyberse."},
                        "level": {"type": "integer", "description": "Filter level/rank/link rating."},
                        "opcodes": {
                            "type": "array",
                            "items": {"type": "integer"},
                            "description": "Optional AnnounceCard RPN opcodes to filter legal declarable cards.",
                        },
                        "limit": {"type": "integer", "default": 20},
                    },
                },
            },
            {
                "name": "ygo_connect",
                "description": (
                    "Connect to a YGOPro server (e.g. s1.ygo233.com:233, password 'ai' for official AI bot or room password for human). "
                    "Uploads deck, optionally readies/starts, and waits for the first interactive prompt."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "host": {"type": "string", "default": "s1.ygo233.com"},
                        "port": {"type": "integer", "default": 233},
                        "player_name": {"type": "string", "default": "PiAgent"},
                        "password": {"type": "string", "default": ""},
                        "deck_name_or_path": {"type": "string", "description": "Deck stem name in deck/ or full .ydk path."},
                        "deck_dict": {
                            "type": "object",
                            "properties": {
                                "main": {"type": "array", "items": {"type": "integer"}},
                                "extra": {"type": "array", "items": {"type": "integer"}},
                                "side": {"type": "array", "items": {"type": "integer"}},
                            },
                            "description": "Optional raw card ID lists instead of .ydk file.",
                        },
                        "auto_ready": {"type": "boolean", "default": True},
                        "auto_start": {"type": "boolean", "default": True},
                        "wait_for_duel": {"type": "boolean", "default": True},
                        "timeout_sec": {"type": "number", "default": 15.0},
                    },
                    "required": ["host"],
                },
            },
            {
                "name": "ygo_lobby_action",
                "description": "Perform room/lobby or side-decking actions: ready, not_ready, to_duelist, to_observer, start, kick, update_deck.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["ready", "not_ready", "to_duelist", "to_observer", "start", "kick", "update_deck"],
                        },
                        "deck_name_or_path": {"type": "string"},
                        "deck_dict": {
                            "type": "object",
                            "properties": {
                                "main": {"type": "array", "items": {"type": "integer"}},
                                "extra": {"type": "array", "items": {"type": "integer"}},
                                "side": {"type": "array", "items": {"type": "integer"}},
                            },
                        },
                        "kick_slot": {"type": "integer"},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "ygo_get_state",
                "description": "Get current room + duel state (LP, turn, phase, hand, both fields, graves, banished, extra, chains, events, pending_prompt).",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "since_event_id": {"type": "integer", "default": 0},
                        "include_desc": {"type": "boolean", "default": False, "description": "Include full card effect text on every zone card."},
                        "compact": {"type": "boolean", "description": "Compact graveyard/removed/extra entries to cut token size (defaults to compact_state config)."},
                    },
                },
            },
            {
                "name": "ygo_wait_for_prompt",
                "description": "Wait until an interactive prompt arrives, duel ends, side-decking begins, or timeout expires.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "timeout_sec": {"type": "number", "default": 30.0},
                        "since_event_id": {"type": "integer", "description": "Optional event cursor; omit to return only events since the previous snapshot."},
                        "compact": {"type": "boolean", "description": "Compact graveyard/removed/extra entries to cut token size (defaults to compact_state config)."},
                    },
                },
            },
            {
                "name": "ygo_act",
                "description": (
                    "Submit a validated response to the current pending_prompt. "
                    "Examples: SelectHand {choice:2}, SelectTp {go_first:true}, "
                    "SelectIdleCmd {action:'summon', index:0} or {action:'battle_phase'} or {action:'end_phase'}, "
                    "SelectBattleCmd {action:'attack', index:0} or {action:'main2'}, "
                    "SelectChain {index:0} or {pass_chain:true}, "
                    "SelectCard {indices:[0]} or {cancel:true}, SelectUnselect {index:0} or {finish:true}, "
                    "SelectPlace {zone_indices:[0]}, SelectSum {indices:[0,1]}, SelectTribute {indices:[0]}, "
                    "SelectEffectYn/SelectYesNo {yes:true}, SelectOption {index:0}, SelectPosition {position:1}, "
                    "SelectCounter {counts:[1,0]}, SortCard/SortChain {order:[0,1]}, "
                    "AnnounceCard {card_id:14558127}, AnnounceRace {races:['Dragon']}, AnnounceAttrib {attributes:['LIGHT']}, AnnounceNumber {index:0}, "
                    "ChangeSide {keep_deck:true} or {swaps:[{out_id|out_name, in_id|in_name, count?:1}]} or {swap_out:[...], swap_in:[...]}."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "object", "description": "Action payload matching pending_prompt instructions."},
                        "wait": {"type": "boolean", "default": True, "description": "Wait for the next prompt or duel end after acting."},
                        "timeout_sec": {"type": "number", "default": 30.0},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "ygo_act_batch",
                "description": (
                    "Execute a sequence of deterministic prompt responses in a single call to minimize round-trip latency and prevent turn timeouts "
                    "(e.g. SelectPlace -> SelectPosition -> SelectYesNo -> SelectCard -> BattlePhase -> Attack). "
                    "Stops cleanly and returns the current state if an unexpected prompt or opponent chain appears."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "actions": {
                            "type": "array",
                            "items": {"type": "object"},
                            "description": "Ordered list of action payloads matching expected sequential prompts.",
                        },
                        "stop_on_opponent_chain": {"type": "boolean", "default": True},
                        "wait_after": {"type": "boolean", "default": True},
                        "step_timeout_sec": {"type": "number", "default": 15.0},
                    },
                    "required": ["actions"],
                },
            },
            {
                "name": "ygo_configure",
                "description": (
                    "Configure helper automation flags: auto_trivial (auto-pick 1-choice option/position), "
                    "auto_random_rps (default true: random Rock-Paper-Scissors), auto_select_tp (default false: let agent choose turn order), "
                    "auto_pass_chain, auto_forced_chain."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "auto_trivial": {"type": "boolean"},
                        "auto_random_rps": {"type": "boolean"},
                        "auto_select_tp": {"type": "boolean"},
                        "auto_rps": {"type": "boolean"},
                        "auto_pass_chain": {"type": "boolean"},
                        "auto_forced_chain": {"type": "boolean"},
                        "auto_save_replay": {"type": "boolean"},
                        "auto_reconcile": {"type": "boolean", "description": "Default true: run end-of-duel reconciliation audit against lingering/off-field state and emit anomalies if any."},
                        "compact_state": {"type": "boolean", "description": "If true, omit redundant controller/location/position metadata on grave/removed/extra cards and trim chat log across all snapshots."},
                    },
                },
            },
            {
                "name": "ygo_chat",
                "description": "Send a chat message in the room/duel.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
            },
            {
                "name": "ygo_surrender",
                "description": "Surrender the current duel (preserving prompt if server rejects surrender), capture .yrp replay, and optionally forfeit BO3 match or save replay under a custom name.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "wait": {"type": "boolean", "default": True},
                        "timeout_sec": {"type": "number", "default": 15.0},
                        "save_replay_name": {"type": "string", "description": "Optional custom .yrp filename to save in data/replay/."},
                        "forfeit_match": {"type": "boolean", "default": False, "description": "If true in a BO3 Match, also disconnect after surrendering to forfeit remaining games."},
                    },
                },
            },
            {
                "name": "ygo_list_replays",
                "description": "List .yrp duel replays captured in the current session and saved in data/replay/.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "limit": {"type": "integer", "default": 30},
                    },
                },
            },
            {
                "name": "ygo_parse_replay",
                "description": "Decompress and parse a YGOPro .yrp (yrp1/yrp2) replay file: inspect header, rules, players, full Main/Extra decks of all players, response count, and optionally export a player's deck to .ydk.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "replay_name_or_path": {"type": "string", "description": "Replay filename in data/replay/ (e.g. '_LastReplay.yrp') or file path."},
                        "include_responses": {"type": "boolean", "default": False},
                        "include_card_desc": {"type": "boolean", "default": False},
                        "export_deck_player": {"type": "integer", "description": "Optional player index (0 or 1) whose deck should be exported as a .ydk file."},
                        "save_deck_name": {"type": "string", "description": "Optional .ydk deck name when export_deck_player is set."},
                    },
                    "required": ["replay_name_or_path"],
                },
            },
            {
                "name": "ygo_save_replay",
                "description": "Save a captured duel replay from the current session to data/replay/<filename>.yrp.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "filename": {"type": "string", "description": "Target .yrp filename (optional; auto-named with timestamp & players if omitted)."},
                        "game_index": {"type": "integer", "default": -1, "description": "Session replay index (-1 for latest game)."},
                    },
                },
            },
            {
                "name": "ygo_top_archetypes",
                "description": "Fetch tournament meta top archetypes tier list (or tournament topping decklists for a specific archetype) from https://ygoprodeck.com/tournaments/top-archetypes/.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "archetype": {"type": "string", "description": "Optional archetype name (e.g. 'Maliss', 'Snake-Eye', 'Blue-Eyes'). Omit to list top archetypes ranking; set to list tournament decks for that archetype."},
                        "format": {"type": "string", "default": "TCG", "description": "TCG, OCG, OCG-AE, OCG-CN, Master Duel, Genesys, World Championship."},
                        "placement": {"type": "string", "default": "All", "description": "All, Winner, Runner-Up, Top 4, Top 8."},
                        "tier": {"type": "string", "default": "auto", "description": "auto, NA (Tier 2+), 3! (Premier), 2!, 1-3 (Casual+)."},
                        "timeframe": {"type": "string", "default": "Format", "description": "Format, Banlist, 1week, 2week, 1month, 3month, 6month, 12month, all, or YYYY-MM-DD."},
                        "only_with_decklist": {"type": "boolean", "default": True},
                        "limit": {"type": "integer", "default": 25},
                        "timeout_sec": {"type": "number", "default": 15.0},
                    },
                },
            },
            {
                "name": "ygo_import_online_deck",
                "description": "Download a popular tournament deck from ygoprodeck.com (by deck URL/slug, or auto-picking a top tournament deck for an archetype/format) and save it as a local .ydk deck.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "deck_url_or_slug": {"type": "string", "description": "YGOPRODeck URL or slug (e.g. 'ignister-maliss-746176'). If omitted, picks from top tournament decks."},
                        "archetype": {"type": "string", "description": "Archetype name when auto-picking from tournament top archetypes (omit to pick #1 meta archetype)."},
                        "format": {"type": "string", "default": "TCG"},
                        "placement": {"type": "string", "default": "All"},
                        "tier": {"type": "string", "default": "auto"},
                        "timeframe": {"type": "string", "default": "Format"},
                        "deck_index": {"type": "integer", "default": 0, "description": "0-based index among matching tournament decklists."},
                        "save_deck_name": {"type": "string", "description": "Custom local .ydk deck name to save under data/deck/."},
                        "save_to_local": {"type": "boolean", "default": True},
                        "check_banlist": {"type": "string", "description": "Optional banlist name (e.g. '2026.10') to validate the imported deck against."},
                        "timeout_sec": {"type": "number", "default": 15.0},
                    },
                },
            },
            {
                "name": "ygo_disconnect",
                "description": "Disconnect cleanly from the YGOPro server.",
                "inputSchema": {"type": "object", "properties": {}},
            },
        ]

    def call_tool(self, name: str, args: dict[str, Any]) -> Any:
        if name == "ygo_list_decks":
            deck_name = args.get("deck_name")
            if deck_name:
                d = self.db.load_deck(deck_name)
                return {
                    "path": d["path"],
                    "main_count": len(d["main"]),
                    "extra_count": len(d["extra"]),
                    "side_count": len(d["side"]),
                    "main": [self.db.get_card(cid).to_summary() for cid in d["main"]],
                    "extra": [self.db.get_card(cid).to_summary() for cid in d["extra"]],
                    "side": [self.db.get_card(cid).to_summary() for cid in d["side"]],
                }
            return {"deck_dir": str(self.data_dir / "deck"), "decks": self.db.list_decks(), "banlists": self.db.list_banlists()}

        if name == "ygo_check_deck":
            return self.db.check_deck(
                deck_name_or_path=args.get("deck_name_or_path"),
                deck_dict=args.get("deck_dict"),
                banlist=args.get("banlist"),
            )

        if name == "ygo_search_cards":
            opcodes = args.get("opcodes")
            limit = int(args.get("limit", 20))
            if opcodes is not None:
                cards = self.db.filter_declarable(opcodes, query=args.get("query", ""), limit=limit)
            else:
                cards = self.db.search_cards(
                    query=args.get("query", ""),
                    card_type=args.get("card_type"),
                    attribute=args.get("attribute"),
                    race=args.get("race"),
                    level=args.get("level"),
                    limit=limit,
                )
            return {"count": len(cards), "cards": [c.to_summary(include_desc=True) for c in cards]}

        if name == "ygo_connect":
            timeout = float(args.get("timeout_sec", 15.0))
            snap = self.client.connect(
                host=args.get("host", "s1.ygo233.com"),
                port=int(args.get("port", 233)),
                player_name=args.get("player_name", "PiAgent"),
                password=args.get("password", ""),
                deck_name_or_path=args.get("deck_name_or_path"),
                deck_dict=args.get("deck_dict"),
                auto_ready=bool(args.get("auto_ready", True)),
                auto_start=bool(args.get("auto_start", True)),
                timeout_sec=min(timeout, 30.0),
            )
            if args.get("wait_for_duel", True) and not snap.get("pending_prompt") and not snap.get("last_error"):
                if snap["stage"] in ("lobby", "rps", "select_tp", "dueling"):
                    snap = self.client.wait_for_prompt(timeout_sec=timeout, since_event_id=0)
            return snap

        if name == "ygo_lobby_action":
            return self.client.lobby_action(
                action=args["action"],
                deck_name_or_path=args.get("deck_name_or_path"),
                deck_dict=args.get("deck_dict"),
                kick_slot=args.get("kick_slot"),
            )

        if name == "ygo_get_state":
            since_ev = args.get("since_event_id")
            return self.client.get_state(
                since_event_id=int(since_ev) if since_ev is not None else 0,
                include_desc=bool(args.get("include_desc", False)),
                compact=args.get("compact"),
            )

        if name == "ygo_wait_for_prompt":
            since_ev = args.get("since_event_id")
            return self.client.wait_for_prompt(
                timeout_sec=float(args.get("timeout_sec", 30.0)),
                since_event_id=int(since_ev) if since_ev is not None else None,
                compact=args.get("compact"),
            )

        if name == "ygo_act":
            return self.client.act(
                action=args["action"],
                wait=bool(args.get("wait", True)),
                timeout_sec=float(args.get("timeout_sec", 30.0)),
            )

        if name == "ygo_act_batch":
            return self.client.act_batch(
                actions=args["actions"],
                stop_on_opponent_chain=bool(args.get("stop_on_opponent_chain", True)),
                wait_after=bool(args.get("wait_after", True)),
                step_timeout_sec=float(args.get("step_timeout_sec", 15.0)),
            )

        if name == "ygo_configure":
            return self.client.configure(
                auto_trivial=args.get("auto_trivial"),
                auto_random_rps=args.get("auto_random_rps"),
                auto_select_tp=args.get("auto_select_tp"),
                auto_rps=args.get("auto_rps"),
                auto_pass_chain=args.get("auto_pass_chain"),
                auto_forced_chain=args.get("auto_forced_chain"),
                auto_save_replay=args.get("auto_save_replay"),
                auto_reconcile=args.get("auto_reconcile"),
                compact_state=args.get("compact_state"),
            )

        if name == "ygo_chat":
            self.client.send_chat(str(args["text"]))
            return {"ok": True}

        if name == "ygo_surrender":
            return self.client.surrender(
                wait=bool(args.get("wait", True)),
                timeout_sec=float(args.get("timeout_sec", 15.0)),
                save_replay_name=args.get("save_replay_name"),
                forfeit_match=bool(args.get("forfeit_match", False)),
            )

        if name == "ygo_list_replays":
            return self.client.list_replays(limit=int(args.get("limit", 30)))

        if name == "ygo_parse_replay":
            return self.client.parse_replay(
                replay_name_or_path=str(args["replay_name_or_path"]),
                include_responses=bool(args.get("include_responses", False)),
                include_card_desc=bool(args.get("include_card_desc", False)),
                export_deck_player=args.get("export_deck_player"),
                save_deck_name=args.get("save_deck_name"),
            )

        if name == "ygo_save_replay":
            return self.client.save_replay(
                filename=args.get("filename"),
                game_index=int(args.get("game_index", -1)),
            )

        if name == "ygo_top_archetypes":
            arch = args.get("archetype")
            if arch:
                return fetch_archetype_decks(
                    archetype=str(arch),
                    format=str(args.get("format", "TCG")),
                    placement=str(args.get("placement", "All")),
                    tier=str(args.get("tier", "auto")),
                    timeframe=str(args.get("timeframe", "Format")),
                    only_with_decklist=bool(args.get("only_with_decklist", True)),
                    limit=int(args.get("limit", 25)),
                    timeout_sec=float(args.get("timeout_sec", 15.0)),
                )
            return fetch_top_archetypes(
                format=str(args.get("format", "TCG")),
                placement=str(args.get("placement", "All")),
                tier=str(args.get("tier", "auto")),
                timeframe=str(args.get("timeframe", "Format")),
                limit=int(args.get("limit", 25)),
                timeout_sec=float(args.get("timeout_sec", 15.0)),
            )

        if name == "ygo_import_online_deck":
            return import_popular_tournament_deck(
                db=self.db,
                deck_url_or_slug=args.get("deck_url_or_slug"),
                archetype=args.get("archetype"),
                format=str(args.get("format", "TCG")),
                placement=str(args.get("placement", "All")),
                tier=str(args.get("tier", "auto")),
                timeframe=str(args.get("timeframe", "Format")),
                deck_index=int(args.get("deck_index", 0)),
                save_deck_name=args.get("save_deck_name"),
                save_to_local=bool(args.get("save_to_local", True)),
                check_banlist=args.get("check_banlist"),
                timeout_sec=float(args.get("timeout_sec", 15.0)),
            )

        if name == "ygo_disconnect":
            self.client.disconnect()
            return {"ok": True}

        raise ValueError(f"Unknown tool: {name}")

    def handle_jsonrpc(self, req: dict[str, Any]) -> Optional[dict[str, Any]]:
        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        if method == "notifications/initialized":
            return None

        if req_id is None:
            return None

        try:
            if method == "initialize":
                proto = params.get("protocolVersion", "2024-11-05")
                result = {
                    "protocolVersion": proto,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "ygopro2-mcp", "version": "1.0.0"},
                }
                return {"jsonrpc": "2.0", "id": req_id, "result": result}

            if method == "ping":
                return {"jsonrpc": "2.0", "id": req_id, "result": {}}

            if method == "tools/list":
                return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": self.tool_definitions()}}

            if method == "tools/call":
                tname = params.get("name", "")
                targs = params.get("arguments") or {}
                try:
                    data = self.call_tool(tname, targs)
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                            "isError": False,
                        },
                    }
                except Exception as exc:
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": f"Error: {exc}"}],
                            "isError": True,
                        },
                    }

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32603, "message": str(exc)},
            }


def run_stdio_server() -> None:
    server = YgoMcpServer()
    use_content_length = False

    while True:
        line = sys.stdin.readline()
        if not line:
            break
        stripped = line.strip()
        if not stripped:
            continue

        if stripped.lower().startswith("content-length:"):
            use_content_length = True
            length = int(stripped.split(":", 1)[1].strip())
            while True:
                hdr = sys.stdin.readline()
                if not hdr or hdr.strip() == "":
                    break
            body = sys.stdin.read(length)
            if not body:
                break
            req = json.loads(body)
        else:
            req = json.loads(stripped)

        resp = server.handle_jsonrpc(req)
        if resp is not None:
            payload = json.dumps(resp, ensure_ascii=False)
            if use_content_length:
                raw = payload.encode("utf-8")
                sys.stdout.write(f"Content-Length: {len(raw)}\r\n\r\n{payload}")
            else:
                sys.stdout.write(payload + "\n")
            sys.stdout.flush()

    server.client.disconnect()


if __name__ == "__main__":
    run_stdio_server()
