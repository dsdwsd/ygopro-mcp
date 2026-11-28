# YGOPro2 Pure-Protocol Core & MCP Server (`ygopro-mcp`)

![Python 3](https://img.shields.io/badge/Python-3.10%2B%20Stdlib%20Only-3776AB?logo=python&logoColor=white)
![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20pip%20%2F%20No%20DLL-success)
![Protocol](https://img.shields.io/badge/YGOPro%20Protocol-0x1362%20%284962%29-blue)
![MCP](https://img.shields.io/badge/MCP-JSON--RPC%202.0%20stdio%20%2B%20HTTP-orange)

**English | [简体中文](README_CN.md)**

**`ygopro-mcp`** is a self-contained, **pure Python 3 stdlib** YGOPro / YGOPro2 binary protocol client, perspective-normalized duel state engine, `.yrp` replay recorder/decoder, online meta deck importer, and MCP (`stdio` + optional HTTP bridge) server built for LLM agents. It requires **zero third-party `pip` packages**, zero Unity / `.NET` runtime, and no native `ocgcore.dll`—ready out of the box for single duels, AI practice, and full BO3 tournament matches on YGOPro-compatible servers.

> [!WARNING]
> **Important Warning: Heavy LLM Token / Quota Consumption!**  
> A single Yu-Gi-Oh! duel typically requires dozens to hundreds of board-state snapshots, card effect lookups, and chain-window decisions, resulting in rapid and heavy token usage. **Please use with caution and ensure you have sufficient LLM quota before starting a duel.**

---

## ✨ Project Highlights

1. **Pure Python 3 Stdlib — Zero External Dependencies**
   - Built exclusively on Python's standard library (`socket`, `struct`, `sqlite3`, `lzma`, `urllib.request`, `html.parser`, `zipfile`, `threading`, `http.server`, `json`). No `pip install`, no GUI client, and no compiled C/C++ `ocgcore.dll` needed across Windows, Linux, or macOS.
2. **Native Binary Protocol & Perspective-Normalized Duel Engine**
   - Full TCP implementation of `CLIENT_VERSION = 0x1362` (`4962`), covering 18 `CTOS` commands, 22 `STOC` packets, 89 `GameMessage` opcodes (with dialect-tolerant parsers and YGOPro2/Sibyl extensions), 23 `Query` bitmasks, and automatic `CTOS_TIME_CONFIRM` keepalive heartbeats.
   - **Perspective Normalization**: Maps raw server seats into consistent `me` / `opponent` views regardless of going 1st or 2nd. Tracks room lobby state, LP, turns/phases, all zones (`MonsterZone` + `EMZ`, `SpellZone` + `FieldZone` + `PendulumZone`, `Hand`, `Deck`, `Grave`, `Removed`, `Extra`), Xyz `Overlay` materials, counters, equip/card targets, negation/summon-limit flags, active chains, incremental event logs (`since_event_id`), and **`lingering_effects`** (`PLAYER_HINT` restrictions, `CARD_HINT`/target protections like *I:P Masquerena* or *Sacred Beast* immunities, delayed End Phase triggers like *Mirrorjade*, rest-of-duel locks like *Dominus* / *Morganite*, and once-per-duel usage tracking)—so sliding-window clients never lose off-field state when pruning old snapshots.
3. **Combinatorial Pre-Validation & Anti-`MSG_RETRY` Solvers**
   - Eliminates malformed agent responses that normally trigger server `MSG_RETRY` loops or disconnects by decoding and pre-validating all **21 interactive prompt types** plus BO3 `ChangeSide` packets locally before transmission.
   - **Built-in Solvers & RPN VM**: Pre-computes valid multi-level / minimal-overflow combinations for `SelectSum` (matching `Ocgcore` subset-minimality rules), valid `SelectTribute` sets, and declarable cards for `AnnounceCard` via a Reverse Polish Notation (`SearchCode`) bytecode evaluator—achieving **`retry_count == 0`** across live AI duel tests.
4. **Low-Latency Batch Execution (`ygo_act_batch`), Safe Surrender & Smart Automation**
   - Executes deterministic multi-step prompt chains (e.g., `SelectPlace` → `SelectPosition` → `SelectYesNo` → `BattlePhase` → `Attack`) inside a single MCP tool call, slashing multi-turn LLM round-trip latency and preventing turn timer expirations.
   - **Safe Circuit Breakers & Non-Destructive Surrender**: Automatically halts batch actions on opponent chains (`stop_on_opponent_chain=True`) or prompt divergence; `ygo_surrender` waits for server confirmation + `.yrp` replay capture without wiping the active prompt if a server blocks early surrender, and supports BO3 match forfeiture.
5. **Native `.yrp` (`yrp1` / `yrp2`) Replay Recording, LZMA Decoding & Deck Extraction**
   - Automatically captures `STOC_REPLAY` / `SIBYL_REPLAY` streams at the end of every duel (including surrendered games and each game of a BO3 Match) and writes standard `.yrp` files (`data/replay/` + `_LastReplay.yrp`) directly playable in YGOPro / YGOPro2 / KoishiPro / MDPro3 GUI clients.
   - Decompresses LZMA1 `yrp1` / `yrp2` headers and streams in pure Python stdlib to inspect player names, Master Rule parameters, full action response sequences, and **complete Main & Extra decklists of all players**—with one-call export of any player's deck to `.ydk`.
6. **Live Tournament Meta Archetypes & Deck Importer (`ygoprodeck.com`)**
   - Connects directly to [YGOPRODeck Top Archetypes](https://ygoprodeck.com/tournaments/top-archetypes/) to query live TCG / OCG / Master Duel tournament meta shares, browse topping decklists by archetype/placement/timeframe, download full Main/Extra/Side lists into local `data/deck/*.ydk`, and immediately validate them against `lflist.conf`.
7. **Tactical Column Warnings, Full BO3 Side-Decking & Batteries-Included `data/`**
   - Injects explicit column hazard warnings when `SelectPlace` shares a column with your own `Infinite Impermanence`; supports full BO3 Match side-decking (`ChangeSide` swaps by card ID or name) and alias-aware `ygo_check_deck` banlist checks.
   - Ships with an offline `data/` bundle (15,000+ cards `cards.cdb`, `strings.conf`, 100+ OCG/TCG banlists, `.ypk`/`.zip` expansion support, and 11 built-in `.ydk` decks, overridable via `YGO_DATA_DIR`), plus both MCP `stdio` and a persistent local HTTP bridge for stateless CLI agents.

## 📂 Project Structure

- `ygopro_core/enums.py` — `CtosMessage`, `StocMessage`, `GameMessage`, `CardLocation`, `CardPosition`, `DuelPhase`, `Query`, `SearchCode`, `CLIENT_VERSION = 4962` (`0x1362`).
- `ygopro_core/card_db.py` — Reader/writer for `.cdb`, `.conf`, `.ypk`/`.zip` expansions, `lflist.conf`, and `.ydk` decks + `is_declarable()` RPN evaluator and `check_deck()`.
- `ygopro_core/protocol.py` — TCP framing (`[uint16_le len][uint8 id][payload]`), UTF-16LE codecs, `CTOS_*` builders, and dialect-tolerant `STOC_*` & `GameMessage` parsers.
- `ygopro_core/duel_state.py` — Perspective-normalized lobby/duel state machine, 21-prompt decoder, combinatorial solvers, column-hazard detector, and binary response validator.
- `ygopro_core/replay.py` — Pure-stdlib `yrp1` / `yrp2` LZMA1 decompressor, header/deck/response parser, `.yrp` recorder, and replay-to-`.ydk` deck exporter.
- `ygopro_core/ygoprodeck.py` — Live tournament meta archetype rankings, topping decklist search, and `.ydk` importer from `ygoprodeck.com/tournaments/top-archetypes/`.
- `ygopro_core/client.py` — Thread-safe `YgoProClient` with `CTOS_TIME_CONFIRM` heartbeat, auto-replay capture, non-destructive `surrender()`, BO3 side-deck builder, `act_batch()`, and `wait_for_prompt()`.
- `mcp_server.py` — Standard MCP JSON-RPC 2.0 `stdio` server (18 tools; auto-detects newline JSON and `Content-Length` framing).
- `mcp_http_bridge.py` & `pi_play_cli.py` — Optional persistent HTTP-to-stdio bridge (`127.0.0.1:19233`) and compact CLI helper for multi-turn terminal agents.
- `integrations/pi/ygopro-mcp.ts` — Reference Pi coding-agent extension featuring **sliding-window snapshot pruning** (auto-prunes superseded duel snapshots in `context` hook, keeping only the latest full snapshot) and `YGO_COMPACT_STATE=1` default.
- `data/` — Bundled `cards.cdb`, `strings.conf`, `lflist.conf`, `expansions/`, `replay/`, and built-in `.ydk` decks.

## 🛠️ MCP Tools

| Tool Name | Description |
| :--- | :--- |
| `ygo_list_decks` | List available `.ydk` decks and banlists, or inspect a specific deck's Main/Extra/Side card breakdown. |
| `ygo_check_deck` | Validate a `.ydk` deck or raw `deck_dict` against `lflist.conf` limits (`Main 40–60`, `Extra <=15`, `Side <=15`, alias-aware copy limits). |
| `ygo_search_cards` | Search `cards.cdb` + expansions by name/archetype/stats/text, or filter declarable cards via `AnnounceCard` RPN opcodes. |
| `ygo_top_archetypes` | Fetch live tournament meta archetype rankings & shares (or topping decklists for a given `archetype`) from `ygoprodeck.com/tournaments/top-archetypes/`. |
| `ygo_import_online_deck` | Download a popular tournament deck from `ygoprodeck.com` (by URL/slug or top meta archetype), save to `data/deck/*.ydk`, and optionally check banlist compliance. |
| `ygo_connect` | Connect to a YGOPro server (e.g. `s1.ygo233.com:233`, password `ai` for AI bot or `M#<room>` for BO3 Match), upload deck, ready/start, and await the first prompt. |
| `ygo_lobby_action` | Execute room lobby actions: `ready`, `not_ready`, `to_duelist`, `to_observer`, `start`, `kick`, `update_deck`. |
| `ygo_get_state` | Retrieve full room & duel snapshot (`lp`, `turn`, `phase`, `me`/`opponent` zones, `chains`, `last_replay`, incremental `events`, `pending_prompt`). |
| `ygo_wait_for_prompt` | Block with timeout until the next actionable `pending_prompt`, side-decking phase, or duel end. |
| `ygo_act` | Pre-validate and submit an action for `pending_prompt` (also supports `{"action": "surrender"}`), optionally awaiting the next prompt. |
| `ygo_act_batch` | Submit an ordered sequence of deterministic actions in one call; stops cleanly on opponent chain, prompt mismatch, or duel end. |
| `ygo_configure` | Toggle client automation & payload flags: `auto_trivial`, `auto_random_rps`, `auto_select_tp`, `auto_pass_chain`, `auto_forced_chain`, `auto_save_replay`, `compact_state`. |
| `ygo_chat` | Send UTF-16LE room/duel chat messages (or AI room commands). |
| `ygo_surrender` | Safely surrender the current duel, wait for `.yrp` replay capture & end/side-decking, optionally save replay under a custom name or forfeit BO3 match. |
| `ygo_list_replays` | List `.yrp` duel replays captured in the current session and saved in `data/replay/`. |
| `ygo_parse_replay` | Decompress and parse a `.yrp` (`yrp1`/`yrp2`) replay: inspect rules, players, full Main/Extra decks of all players, responses, and optionally export a player's deck to `.ydk`. |
| `ygo_save_replay` | Save a session-captured replay buffer to `data/replay/<filename>.yrp`. |
| `ygo_disconnect` | Cleanly close the TCP socket and background receiver thread. |

## 🚀 Quick Start

### 1. MCP Client Config (Claude Desktop / Cursor / Windsurf)

```json
{
  "mcpServers": {
    "ygopro2": {
      "command": "python",
      "args": ["/path/to/ygopro-mcp/mcp_server.py"]
    }
  }
}
```

> Set `YGO_DATA_DIR` in `env` if you want to point to an external YGOPro / YGOPro2 installation directory instead of the bundled `./data` folder. Set `YGO_COMPACT_STATE=1` (or call `ygo_configure({"compact_state": true})`) to strip redundant zone metadata from graveyard/removed/extra cards and trim chat history; `ygo_wait_for_prompt` also auto-tracks the latest event cursor when `since_event_id` is omitted.

### 2. Pi Agent Integration (Sliding-Window Snapshot Pruning & Auto-Reconcile)

Copy `integrations/pi/ygopro-mcp.ts` into your Pi extensions folder (`~/.pi/agent/extensions/`). By default it prunes older `ygopro_mcp` duel snapshots before each LLM request via Pi's `context` hook—keeping **only the latest full snapshot** and collapsing stale turns into 1-line summaries (while `duel.lingering_effects` preserves all off-field/delayed/OPD effects & turn counters). You can switch back to **full snapshot history** anytime via `/ygopro memory full` (or `/ygopro prune off`, `YGO_KEEP_ALL_SNAPSHOTS=1`, or `ygo_configure({"keep_all_snapshots": true})`) and restore latest-only mode with `/ygopro memory latest`.

**Auto-Reconcile (enabled by default)**: When a duel ends after using latest-only mode, the tool retains the full per-turn timeline in memory, runs an end-of-duel audit (`reconcile_report`) against both players' cards & trace events, and attaches `[AUTO-RECONCILE CHECK]` so the agent can immediately spot any missed/stale lingering effect and patch the code + tests. Toggle with `/ygopro reconcile on|off` or `ygo_configure({"auto_reconcile": false})`.

### 2. Persistent HTTP Bridge & CLI Mode (Optional)

For stateless shell/terminal agents that invoke separate CLI commands per turn:

```bash
# Start the persistent local bridge daemon (defaults to 127.0.0.1:19233)
python mcp_http_bridge.py 19233

# Fetch top TCG meta archetypes or import the #1 tournament deck directly into data/deck/
python pi_play_cli.py call ygo_top_archetypes '{"format":"TCG","timeframe":"Banlist","limit":5}'
python pi_play_cli.py call ygo_import_online_deck '{"format":"TCG","timeframe":"Banlist","save_deck_name":"MetaTop1"}'

# Connect to an AI room, play, or surrender and inspect the saved .yrp replay
python pi_play_cli.py call ygo_connect '{"host":"s1.ygo233.com","port":233,"password":"ai","deck_name_or_path":"Blue Eyes"}'
python pi_play_cli.py call ygo_surrender '{"save_replay_name":"my_duel"}'
python pi_play_cli.py call ygo_parse_replay '{"replay_name_or_path":"my_duel.yrp"}'
```

## 🧪 Verification

```bash
# Offline unit tests for all 21 prompt validators, column warnings & banlist check + live MCP stdio AI duel
python test_protocol_and_mcp.py

# Live YGOPRODeck top-archetypes import + 1-turn duel + surrender + .yrp replay decode & opponent deck export
python test_replay_and_meta.py

# Direct YgoProClient duel against live server AI (asserts retry_count == 0)
python test_ai_duel.py

# Full two-client BO3 Match test with side-decking and loser turn-order selection
python test_bo3_match.py
```
