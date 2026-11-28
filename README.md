# YGOPro2 Pure-Protocol Core & MCP Server (`ygopro-mcp`)

A self-contained, **pure Python 3 stdlib** YGOPro/YGOPro2 protocol client, duel state engine, and MCP (`stdio`) server for LLM agents. Zero Unity, `.NET`, `ocgcore.dll`, or third-party `pip` dependencies.

## Features

- **Pure Python 3 Stdlib** — Uses only `socket`, `struct`, `sqlite3`, `zipfile`, `threading`, and `json`.
- **Full YGOPro2 Protocol & State Machine** — Tracks room lobby, LP, turns, phases, both players' zones, Xyz materials, chains, counters, incremental event logs, and BO3 Match scoring.
- **Anti-`MSG_RETRY` Validation** — Pre-validates and encodes responses (`SelectSum`, `SelectTribute`, `SelectPlace`, `SelectUnselect`, `AnnounceCard` RPN evaluator, `ChangeSide`, etc.) before sending packets.
- **Batch Execution (`ygo_act_batch`)** — Executes sequential deterministic prompts (e.g. `SelectPlace` → `SelectPosition` → `SelectYesNo` → `BattlePhase` → `Attack`) inside a single call to minimize round-trip latency and prevent turn timeouts, while cleanly stopping on opponent chains or prompt mismatches.
- **Banlist Checking (`ygo_check_deck`)** — Parses `lflist.conf` and validates `.ydk` or raw `deck_dict` lists against current format limits before queueing.
- **Column Safety Hints** — `SelectPlace` warns when a Monster Zone shares a column with your own `Infinite Impermanence` (`无限泡影`).
- **Self-Contained `data/`** — Ships with official `cards.cdb`, `strings.conf`, `lflist.conf`, `expansions/`, and built-in starter/structure `.ydk` decks (`YGO_DATA_DIR` can override at runtime).

## Project Structure

- `ygopro_core/enums.py` — `CtosMessage`, `StocMessage`, `GameMessage`, `CardLocation`, `CardPosition`, `DuelPhase`, `Query`, `SearchCode`, `CLIENT_VERSION = 4962` (`0x1362`).
- `ygopro_core/card_db.py` — Reader for `.cdb`, `.conf`, `.ypk`, `lflist.conf`, and `.ydk` decks + `is_declarable()` RPN evaluator and `check_deck()`.
- `ygopro_core/protocol.py` — TCP framing (`[uint16_le len][uint8 id][payload]`), UTF-16LE codecs, `CTOS_*` builders, `STOC_*` & `GameMessage` parsers.
- `ygopro_core/duel_state.py` — Room/duel state machine, combinatorial solvers, and binary response validator.
- `ygopro_core/client.py` — Thread-safe `YgoProClient` with `CTOS_TIME_CONFIRM` heartbeat, empty `SelectChain` auto-pass, automatic random RPS, `act_batch()`, and `wait_for_prompt()`.
- `mcp_server.py` — Standard MCP JSON-RPC 2.0 `stdio` server (auto-detects newline JSON and `Content-Length` framing).
- `mcp_http_bridge.py` & `pi_play_cli.py` — Optional persistent HTTP-to-stdio bridge and CLI helper for multi-turn terminal agents.

## MCP Tools

- `ygo_list_decks` — List `.ydk` decks and available banlists, or inspect a deck's cards.
- `ygo_check_deck` — Validate a deck against `lflist.conf` limits (`Main 40-60`, `Extra <=15`, `Side <=15`).
- `ygo_search_cards` — Search `cards.cdb` + expansions or filter `AnnounceCard` opcodes.
- `ygo_connect` — Connect to a YGOPro server (e.g. `s1.ygo233.com:233`, password `ai` for AI bot or `M#<room>` for BO3 Match), upload deck, ready/start, and wait for the first prompt.
- `ygo_lobby_action` — `ready`, `not_ready`, `to_duelist`, `to_observer`, `start`, `kick`, `update_deck`.
- `ygo_get_state` — Full duel state snapshot (`lp`, `turn`, `phase`, `me`/`opponent` zones, `chains`, incremental `events`, `pending_prompt`).
- `ygo_wait_for_prompt` — Wait with timeout until next prompt, duel end, or side-decking.
- `ygo_act` — Validate and submit response to `pending_prompt`.
- `ygo_act_batch` — Submit an ordered list of sequential actions in a single call.
- `ygo_configure` — Configure `auto_trivial`, `auto_random_rps`, `auto_select_tp`, `auto_pass_chain`, `auto_forced_chain`.
- `ygo_chat` / `ygo_surrender` / `ygo_disconnect`.

## Usage (MCP Client Config)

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

Set `YGO_DATA_DIR` if you want to point to an external YGOPro/YGOPro2 directory instead of the bundled `data/` folder.

## Verification

```bash
python test_protocol_and_mcp.py
python test_ai_duel.py
python test_bo3_match.py
```
