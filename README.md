# YGOPro2 Pure-Protocol Core & MCP Server (`ygopro-mcp`)

![Python 3](https://img.shields.io/badge/Python-3.10%2B%20Stdlib%20Only-3776AB?logo=python&logoColor=white)
![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20pip%20%2F%20No%20DLL-success)
![Protocol](https://img.shields.io/badge/YGOPro%20Protocol-0x1362%20%284962%29-blue)
![MCP](https://img.shields.io/badge/MCP-JSON--RPC%202.0%20stdio%20%2B%20HTTP-orange)

**English | [简体中文](README_CN.md)**

**`ygopro-mcp`** is a self-contained, **pure Python 3 stdlib** YGOPro / YGOPro2 binary protocol client, perspective-normalized duel state engine, and MCP (`stdio` + optional HTTP bridge) server built for LLM agents. It requires **zero third-party `pip` packages**, zero Unity / `.NET` runtime, and no native `ocgcore.dll`—ready out of the box for single duels, AI practice, and full BO3 tournament matches on YGOPro-compatible servers.

> [!WARNING]
> **Important Warning: Heavy LLM Token / Quota Consumption!**  
> A single Yu-Gi-Oh! duel typically requires dozens to hundreds of board-state snapshots, card effect lookups, and chain-window decisions, resulting in rapid and heavy token usage. **Please use with caution and ensure you have sufficient LLM quota before starting a duel.**

---

## ✨ Project Highlights

1. **Pure Python 3 Stdlib — Zero External Dependencies**
   - Built exclusively on Python's standard library (`socket`, `struct`, `sqlite3`, `zipfile`, `threading`, `http.server`, `json`). No `pip install`, no GUI client, and no compiled C/C++ `ocgcore.dll` needed across Windows, Linux, or macOS.
2. **Native Binary Protocol & Perspective-Normalized Duel Engine**
   - Full TCP implementation of `CLIENT_VERSION = 0x1362` (`4962`), covering 18 `CTOS` commands, 22 `STOC` packets, 89 `GameMessage` opcodes (with dialect-tolerant parsers and YGOPro2/Sibyl extensions), 23 `Query` bitmasks, and automatic `CTOS_TIME_CONFIRM` keepalive heartbeats.
   - **Perspective Normalization**: Maps raw server seats into consistent `me` / `opponent` views regardless of going 1st or 2nd. Tracks room lobby state, LP, turns/phases, all zones (`MonsterZone` + `EMZ`, `SpellZone` + `FieldZone` + `PendulumZone`, `Hand`, `Deck`, `Grave`, `Removed`, `Extra`), Xyz `Overlay` materials, counters, equip/card targets, negation/summon-limit flags, active chains, and incremental event logs (`since_event_id`), while masking unrevealed opponent cards and preserving public knowledge (`hand_known`, `extra_faceup`).
3. **Combinatorial Pre-Validation & Anti-`MSG_RETRY` Solvers**
   - Eliminates malformed agent responses that normally trigger server `MSG_RETRY` loops or disconnects by decoding and pre-validating all **21 interactive prompt types** plus BO3 `ChangeSide` packets locally before transmission.
   - **Built-in Solvers & RPN VM**: Pre-computes valid multi-level / minimal-overflow combinations for `SelectSum` (matching `Ocgcore` subset-minimality rules), valid `SelectTribute` sets, and declarable cards for `AnnounceCard` via a Reverse Polish Notation (`SearchCode`) bytecode evaluator—achieving **`retry_count == 0`** across live AI duel tests.
4. **Low-Latency Batch Execution (`ygo_act_batch`) & Smart Automation**
   - Executes deterministic multi-step prompt chains (e.g., `SelectPlace` → `SelectPosition` → `SelectYesNo` → `BattlePhase` → `Attack`) inside a single MCP tool call, slashing multi-turn LLM round-trip latency and preventing turn timer expirations.
   - **Safe Circuit Breakers**: Automatically halts without sending invalid bytes if the opponent chains (`stop_on_opponent_chain=True`), if the server prompt diverges from expectation, or when the game ends. Configurable automation handles empty `SelectChain` passes, random RPS, and single-choice prompts automatically.
5. **Tactical Column Warnings, Full BO3 Side-Decking & Banlist Validation**
   - **Column Hazard Hints**: `SelectPlace` / `SelectDisfield` inspects column alignment and injects explicit warnings when a candidate Monster Zone shares a column with your own `Infinite Impermanence`.
   - **End-to-End BO3 Match Support**: Tracks match scores, loser-decides-turn (`SelectTp`), cumulative `opponent_seen_cards` across games, and smart `ChangeSide` swaps by card ID or name (auto-routing Fusion/Synchro/Xyz/Link monsters to the Extra Deck while enforcing strict Main/Extra/Side count invariance).
   - **Banlist Compliance (`ygo_check_deck`)**: Parses `lflist.conf` and validates `.ydk` files or raw deck dictionaries (`Main 40–60`, `Extra <=15`, `Side <=15`, and alias-grouped `0/1/2/3` copy limits) prior to queueing.
6. **Batteries-Included `data/` & Dual Transport (MCP `stdio` + HTTP Bridge)**
   - Ships with an offline `data/` bundle containing 15,000+ cards (`cards.cdb`), `strings.conf`, 100+ historical & current OCG/TCG banlists (`lflist.conf`), `.ypk`/`.zip` expansion archive support, and 11 ready-to-play `.ydk` decks (overridable via `YGO_DATA_DIR`).
   - `mcp_server.py` auto-detects both newline-delimited JSON and `Content-Length` stdio framing, while `mcp_http_bridge.py` + `pi_play_cli.py` provide a persistent local HTTP daemon for stateless CLI / shell agents.

## 📂 Project Structure

- `ygopro_core/enums.py` — `CtosMessage`, `StocMessage`, `GameMessage`, `CardLocation`, `CardPosition`, `DuelPhase`, `Query`, `SearchCode`, `CLIENT_VERSION = 4962` (`0x1362`).
- `ygopro_core/card_db.py` — Reader for `.cdb`, `.conf`, `.ypk`/`.zip` expansions, `lflist.conf`, and `.ydk` decks + `is_declarable()` RPN evaluator and `check_deck()`.
- `ygopro_core/protocol.py` — TCP framing (`[uint16_le len][uint8 id][payload]`), UTF-16LE codecs, `CTOS_*` builders, and dialect-tolerant `STOC_*` & `GameMessage` parsers.
- `ygopro_core/duel_state.py` — Perspective-normalized lobby/duel state machine, 21-prompt decoder, combinatorial solvers, column-hazard detector, and binary response validator.
- `ygopro_core/client.py` — Thread-safe `YgoProClient` with `CTOS_TIME_CONFIRM` heartbeat, empty `SelectChain` auto-pass, automatic random RPS, BO3 side-deck builder, `act_batch()`, and `wait_for_prompt()`.
- `mcp_server.py` — Standard MCP JSON-RPC 2.0 `stdio` server (auto-detects newline JSON and `Content-Length` framing).
- `mcp_http_bridge.py` & `pi_play_cli.py` — Optional persistent HTTP-to-stdio bridge (`127.0.0.1:19233`) and compact CLI helper for multi-turn terminal agents.
- `data/` — Bundled `cards.cdb`, `strings.conf`, `lflist.conf`, `expansions/`, and 11 built-in `.ydk` decks.

## 🛠️ MCP Tools

| Tool Name | Description |
| :--- | :--- |
| `ygo_list_decks` | List available `.ydk` decks and banlists, or inspect a specific deck's Main/Extra/Side card breakdown. |
| `ygo_check_deck` | Validate a `.ydk` deck or raw `deck_dict` against `lflist.conf` limits (`Main 40–60`, `Extra <=15`, `Side <=15`, alias-aware copy limits). |
| `ygo_search_cards` | Search `cards.cdb` + expansions by name/archetype/stats/text, or filter declarable cards via `AnnounceCard` RPN opcodes. |
| `ygo_connect` | Connect to a YGOPro server (e.g. `s1.ygo233.com:233`, password `ai` for AI bot or `M#<room>` for BO3 Match), upload deck, ready/start, and await the first prompt. |
| `ygo_lobby_action` | Execute room lobby actions: `ready`, `not_ready`, `to_duelist`, `to_observer`, `start`, `kick`, `update_deck`. |
| `ygo_get_state` | Retrieve full room & duel snapshot (`lp`, `turn`, `phase`, `me`/`opponent` zones, `chains`, incremental `events`, `pending_prompt`). |
| `ygo_wait_for_prompt` | Block with timeout until the next actionable `pending_prompt`, side-decking phase, or duel end. |
| `ygo_act` | Pre-validate and submit an action for the current `pending_prompt`, optionally awaiting the next prompt. |
| `ygo_act_batch` | Submit an ordered sequence of deterministic actions in one call; stops cleanly on opponent chain, prompt mismatch, or duel end. |
| `ygo_configure` | Toggle client automation flags: `auto_trivial`, `auto_random_rps`, `auto_select_tp`, `auto_pass_chain`, `auto_forced_chain`. |
| `ygo_chat` | Send UTF-16LE room/duel chat messages (or AI room commands). |
| `ygo_surrender` | Surrender the current game and wait for BO3 side-decking or match end. |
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

> Set `YGO_DATA_DIR` in `env` if you want to point to an external YGOPro / YGOPro2 installation directory instead of the bundled `./data` folder.

### 2. Persistent HTTP Bridge & CLI Mode (Optional)

For stateless shell/terminal agents that invoke separate CLI commands per turn:

```bash
# Start the persistent local bridge daemon (defaults to 127.0.0.1:19233)
python mcp_http_bridge.py 19233

# Connect to an AI room and print a compact duel state summary
python pi_play_cli.py call ygo_connect '{"host":"s1.ygo233.com","port":233,"password":"ai","deck_name_or_path":"Blue Eyes"}'

# Execute sequential actions in a single batch
python pi_play_cli.py batch '[{"place":"M3"},{"position":"faceup_attack"}]'
```

## 🧪 Verification

```bash
# Offline unit tests for all 21 prompt validators, column warnings & banlist check + live MCP stdio AI duel
python test_protocol_and_mcp.py

# Direct YgoProClient duel against live server AI (asserts retry_count == 0)
python test_ai_duel.py

# Full two-client BO3 Match test with side-decking and loser turn-order selection
python test_bo3_match.py
```
