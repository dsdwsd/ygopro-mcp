# YGOPro2 Pure-Protocol Core & MCP Server (`ygopro-mcp`)

![Python 3](https://img.shields.io/badge/Python-3.10%2B%20Stdlib%20Only-3776AB?logo=python&logoColor=white)
![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero%20pip%20%2F%20No%20DLL-success)
![Protocol](https://img.shields.io/badge/YGOPro%20Protocol-0x1362%20%284962%29-blue)
![MCP](https://img.shields.io/badge/MCP-JSON--RPC%202.0%20stdio%20%2B%20HTTP-orange)

**[简体中文](#简体中文) | [English](#english)**

---

## 简体中文

**`ygopro-mcp`** 是一个**纯 Python 3 标准库实现**的 YGOPro / YGOPro2 底层二进制协议客户端、全量决斗状态机引擎与 MCP（Model Context Protocol）服务端，专为大语言模型（LLM）与 AI Agent 打造。**零第三方 `pip` 依赖**，无需安装 Unity、`.NET` 运行时或编译本地 `ocgcore.dll`，开箱即可连接主流 YGOPro 服务器（如 233 服、MyCard 等兼容服）进行单局、AI 练习及完整 BO3 比赛对局。

> [!WARNING]
> **重要提醒：此项目会剧烈消耗 LLM 额度，请在额度充足的情况下谨慎使用！**  
> 单局游戏王对局往往涉及数十至上百轮盘面状态快照、卡面效果检索与连锁时点决策，上下文体积大且调用极其频繁，Token 消耗速度极快。

### ✨ 项目特色

1. **纯 Python 3 标准库・真正零外部依赖**
   - 仅依赖 `socket`、`struct`、`sqlite3`、`zipfile`、`threading`、`http.server`、`json` 等内置模块，无需 `pip install` 任何第三方包，无需图形客户端或 C++ 动态库（`ocgcore.dll`），跨平台即拷即用。
2. **原生二进制协议直连与视角归一化状态机**
   - 完整实现 YGOPro / YGOPro2 TCP 协议栈（`CLIENT_VERSION = 0x1362 / 4962`，覆盖 18 种 `CTOS`、22 种 `STOC`、89 种 `GameMessage` 与 23 种 `Query` 掩码，兼容 YGOPro2 / Sibyl 扩展消息与多种数据包变体），内置后台接收线程与 `CTOS_TIME_CONFIRM` 自动心跳保活。
   - **视角自动归一化**：无论先攻或后攻，统一映射为 `me` / `opponent` 视角；完整维护房间大厅、LP、回合阶段、全区域卡牌（主怪兽区、额外怪兽区 EMZ、魔陷/场地/灵摆区、墓地、除外、额外卡组）、超量叠放素材（`Overlay`）、指示物、装备/永续指向、无效化与苏生限制状态、当前连锁栈及增量事件日志（`since_event_id`），并对未知对手卡牌严格执行暗牌遮罩（同时保留已公开手牌与表侧额外情报）。
3. **组合预校验求解器・彻底告别 `MSG_RETRY` 死循环**
   - 针对 LLM 直接输出动作极易触发非法字节流导致服务端返回 `MSG_RETRY` 甚至断线的痛点，完整解码并在本地预校验 **21 种交互提示（Prompt）** 及 BO3 换备响应。
   - **内置数学求解器与逆波兰虚拟机（RPN VM）**：自动预计算同调/仪式等双等级精确与超额凑数（`SelectSum`，精确复刻 `Ocgcore` 最小子集溢出规则）、祭品解放组合（`SelectTribute`），并通过字节码虚拟机解析 `AnnounceCard` 宣言条件直接给出合法候选卡列表，实测 AI 完整对局达成 **`retry_count == 0`**。
4. **低延迟批量动作（`ygo_act_batch`）与降噪自动化**
   - 支持在单次工具调用中连续执行确定性操作链（例如：`选格 SelectPlace` → `选表示形式 SelectPosition` → `确认效果 SelectYesNo` → `进战阶` → `宣言攻击`），显著降低多轮 LLM 推理延迟与烧绳超时风险。
   - **智能安全熔断**：一旦检测到对手插入连锁（`SelectChain`）、服务端实际提示与预期不符或对局结束，立即无损停机并将最新盘面交回模型决策；同时内置空连锁自动放行、自动猜拳、唯一选项自动确认等可配置降噪开关。
5. **实战战术预警、完整 BO3 备牌局与禁卡表校验**
   - **《无限泡影》纵列预警**：在 `SelectPlace` / `SelectDisfield` 选格阶段自动扫描纵列状态，当可选怪兽区与己方《无限泡影》处于同一纵列时主动注入显式警告提示。
   - **全流程 BO3 Match 支持**：完整支持三局两胜比分追踪、跨局累计对手已暴露卡池（`opponent_seen_cards`）、败者决定先后攻，以及基于卡名或卡密的智能换 Side（自动区分主卡组与融合/同调/超量/连接额外卡组，严格校验主/副/额外张数守恒）。
   - **禁卡表合规检查（`ygo_check_deck`）**：解析 `lflist.conf`，自动按同名异画（`alias`）合并计算 `0/1/2/3` 投入上限，进房前即可完成卡组体检。
6. **自带完整离线数据与双模接入（MCP `stdio` + 持久化 HTTP 桥接）**
   - 仓库内置开箱即用的 `data/` 目录（含 15,000+ 张卡牌 `cards.cdb`、`strings.conf`、100+ 期历史与最新 OCG/TCG `lflist.conf`、扩展包 `.ypk`/`.zip` 直读支持及 11 套预置 `.ydk` 卡组），亦可通过环境变量 `YGO_DATA_DIR` 指向任意本地 YGOPro 目录。
   - `mcp_server.py` 自动识别换行分隔 JSON 与 `Content-Length` 标准帧格式；同时提供 `mcp_http_bridge.py` 与 `pi_play_cli.py`，让基于命令行 / Bash 的终端型 Agent 也能跨进程保持长连接打完完整对局。

### 📂 项目结构

- `ygopro_core/enums.py` — 协议常量与枚举（`CtosMessage`、`StocMessage`、`GameMessage`、`CardLocation`、`CardPosition`、`DuelPhase`、`Query`、`SearchCode`、`CLIENT_VERSION = 4962`）。
- `ygopro_core/card_db.py` — `.cdb` SQLite 卡库、`.ypk`/`.zip` 扩展包、`strings.conf`、`lflist.conf` 与 `.ydk` 读取器；包含 `is_declarable()` 逆波兰求值器与 `check_deck()` 禁卡表校验器。
- `ygopro_core/protocol.py` — TCP 二进制封包/拆包（`[uint16_le len][uint8 id][payload]`）、UTF-16LE 编解码、`CTOS_*` 构造器及多方言兼容的 `STOC_*` / `GameMessage` 解析器。
- `ygopro_core/duel_state.py` — 房间与决斗状态机、21 类 Prompt 解码器、组合求解器、泡影同列检测及二进制响应预校验器。
- `ygopro_core/client.py` — 线程安全的 `YgoProClient`，内置 `CTOS_TIME_CONFIRM` 心跳、自动猜拳/空连锁放行、BO3 换备构造器、`act_batch()` 与 `wait_for_prompt()`。
- `mcp_server.py` — 标准 MCP JSON-RPC 2.0 `stdio` 服务端（自动兼容换行 JSON 与 `Content-Length` 头部帧）。
- `mcp_http_bridge.py` & `pi_play_cli.py` — 可选的本地持久化 HTTP 转 `stdio` 守护桥接服务（默认 `127.0.0.1:19233`）与紧凑盘面格式化 CLI 工具。
- `data/` — 内置卡牌数据库、词条配置、禁卡表、测试扩展包与 11 套预置 `.ydk` 卡组。

### 🛠️ MCP 工具一览

| 工具名称 | 功能说明 |
| :--- | :--- |
| `ygo_list_decks` | 列出所有可用 `.ydk` 卡组与禁卡表名称，或查看指定卡组的主/额外/副卡组卡牌明细。 |
| `ygo_check_deck` | 按指定 `lflist.conf` 禁卡表校验卡组构筑（主卡组 40–60、额外 ≤15、副卡组 ≤15 及同名卡限额）。 |
| `ygo_search_cards` | 按关键词、卡名、字段、类型、属性、种族、星级检索卡牌，或按 `AnnounceCard` 字节码过滤可宣言卡。 |
| `ygo_connect` | 连接 YGOPro 服务器（如 `s1.ygo233.com:233`，密码填 `ai` 进人机房，`M#<房名>` 进 BO3 比赛房），上传卡组、准备并等待首个可操作提示。 |
| `ygo_lobby_action` | 房间大厅操作：`ready`、`not_ready`、`to_duelist`、`to_observer`、`start`、`kick`、`update_deck`。 |
| `ygo_get_state` | 获取当前房间与决斗完整快照（LP、回合、阶段、双方各区域卡牌、当前连锁、增量事件流及 `pending_prompt`）。 |
| `ygo_wait_for_prompt` | 带超时阻塞等待下一个需要玩家决策的 `pending_prompt`、换备阶段或决斗结束。 |
| `ygo_act` | 对当前 `pending_prompt` 进行本地合法性校验并提交响应，可选等待下一提示返回。 |
| `ygo_act_batch` | 在单次调用中按序提交多步动作；遇对手连锁、提示不匹配或决斗结束时自动安全中断。 |
| `ygo_configure` | 动态调整自动化策略：`auto_trivial`、`auto_random_rps`、`auto_select_tp`、`auto_pass_chain`、`auto_forced_chain`。 |
| `ygo_chat` | 向房间/对手发送 UTF-16LE 聊天消息（或人机房指令）。 |
| `ygo_surrender` | 发送投降请求并等待进入 BO3 换备阶段或决斗结算。 |
| `ygo_disconnect` | 安全关闭底层 Socket 连接与后台接收线程。 |

### 🚀 快速开始

#### 1. 标准 MCP 客户端接入（Claude Desktop / Cursor / Windsurf 等）

在 MCP 客户端配置文件中添加：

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

> 如需加载外部 YGOPro / YGOPro2 客户端目录（包含自定义卡图扩展包 `.ypk` 或最新卡库），可在环境变量中设置 `YGO_DATA_DIR` 覆盖默认的 `./data` 目录。

#### 2. 终端 Agent 持久化 HTTP 桥接与 CLI 模式（可选）

对于每次通过独立 Shell 命令调用工具的终端型 Agent，可先启动本地 HTTP 桥接守护进程以保持长连接：

```bash
# 后台启动持久化桥接服务（默认监听 127.0.0.1:19233）
python mcp_http_bridge.py 19233

# 使用 CLI 连接 233 服 AI 房间并查看格式化盘面
python pi_play_cli.py call ygo_connect '{"host":"s1.ygo233.com","port":233,"password":"ai","deck_name_or_path":"Blue Eyes"}'

# 单步或批量执行动作
python pi_play_cli.py batch '[{"place":"M3"},{"position":"faceup_attack"}]'
```

### 🧪 测试与验证

```bash
# 离线测试全 21 类 Prompt 解码/预校验器、泡影纵列预警、禁卡表检查 + 在线 MCP stdio 人机联调
python test_protocol_and_mcp.py

# 直连 s1.ygo233.com:233 与服务端 AI 进行实战对局（断言全程 retry_count == 0）
python test_ai_duel.py

# 启动双 MCP 进程在服务器进行完整 BO3 Match 对局、跨局换 Side 与败者选先后攻验证
python test_bo3_match.py
```

---

## English

**`ygopro-mcp`** is a self-contained, **pure Python 3 stdlib** YGOPro / YGOPro2 binary protocol client, perspective-normalized duel state engine, and MCP (`stdio` + optional HTTP bridge) server built for LLM agents. It requires **zero third-party `pip` packages**, zero Unity / `.NET` runtime, and no native `ocgcore.dll`—ready out of the box for single duels, AI practice, and full BO3 tournament matches on YGOPro-compatible servers.

> [!WARNING]
> **Important Warning: Heavy LLM Token / Quota Consumption!**  
> A single Yu-Gi-Oh! duel typically requires dozens to hundreds of board-state snapshots, card effect lookups, and chain-window decisions, resulting in rapid and heavy token usage. **Please use with caution and ensure you have sufficient LLM quota before starting a duel.**

### ✨ Project Highlights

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
   - **Column Hazard Hints**: `SelectPlace` / `SelectDisfield` inspects column alignment and injects explicit warnings when a candidate Monster Zone shares a column with your own `Infinite Impermanence` (`无限泡影`).
   - **End-to-End BO3 Match Support**: Tracks match scores, loser-decides-turn (`SelectTp`), cumulative `opponent_seen_cards` across games, and smart `ChangeSide` swaps by card ID or name (auto-routing Fusion/Synchro/Xyz/Link monsters to the Extra Deck while enforcing strict Main/Extra/Side count invariance).
   - **Banlist Compliance (`ygo_check_deck`)**: Parses `lflist.conf` and validates `.ydk` files or raw deck dictionaries (`Main 40–60`, `Extra <=15`, `Side <=15`, and alias-grouped `0/1/2/3` copy limits) prior to queueing.
6. **Batteries-Included `data/` & Dual Transport (MCP `stdio` + HTTP Bridge)**
   - Ships with an offline `data/` bundle containing 15,000+ cards (`cards.cdb`), `strings.conf`, 100+ historical & current OCG/TCG banlists (`lflist.conf`), `.ypk`/`.zip` expansion archive support, and 11 ready-to-play `.ydk` decks (overridable via `YGO_DATA_DIR`).
   - `mcp_server.py` auto-detects both newline-delimited JSON and `Content-Length` stdio framing, while `mcp_http_bridge.py` + `pi_play_cli.py` provide a persistent local HTTP daemon for stateless CLI / shell agents.

### 📂 Project Structure

- `ygopro_core/enums.py` — `CtosMessage`, `StocMessage`, `GameMessage`, `CardLocation`, `CardPosition`, `DuelPhase`, `Query`, `SearchCode`, `CLIENT_VERSION = 4962` (`0x1362`).
- `ygopro_core/card_db.py` — Reader for `.cdb`, `.conf`, `.ypk`/`.zip` expansions, `lflist.conf`, and `.ydk` decks + `is_declarable()` RPN evaluator and `check_deck()`.
- `ygopro_core/protocol.py` — TCP framing (`[uint16_le len][uint8 id][payload]`), UTF-16LE codecs, `CTOS_*` builders, and dialect-tolerant `STOC_*` & `GameMessage` parsers.
- `ygopro_core/duel_state.py` — Perspective-normalized lobby/duel state machine, 21-prompt decoder, combinatorial solvers, column-hazard detector, and binary response validator.
- `ygopro_core/client.py` — Thread-safe `YgoProClient` with `CTOS_TIME_CONFIRM` heartbeat, empty `SelectChain` auto-pass, automatic random RPS, BO3 side-deck builder, `act_batch()`, and `wait_for_prompt()`.
- `mcp_server.py` — Standard MCP JSON-RPC 2.0 `stdio` server (auto-detects newline JSON and `Content-Length` framing).
- `mcp_http_bridge.py` & `pi_play_cli.py` — Optional persistent HTTP-to-stdio bridge (`127.0.0.1:19233`) and compact CLI helper for multi-turn terminal agents.
- `data/` — Bundled `cards.cdb`, `strings.conf`, `lflist.conf`, `expansions/`, and 11 built-in `.ydk` decks.

### 🛠️ MCP Tools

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

### 🚀 Quick Start

#### 1. MCP Client Config (Claude Desktop / Cursor / Windsurf)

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

#### 2. Persistent HTTP Bridge & CLI Mode (Optional)

For stateless shell/terminal agents that invoke separate CLI commands per turn:

```bash
# Start the persistent local bridge daemon (defaults to 127.0.0.1:19233)
python mcp_http_bridge.py 19233

# Connect to an AI room and print a compact duel state summary
python pi_play_cli.py call ygo_connect '{"host":"s1.ygo233.com","port":233,"password":"ai","deck_name_or_path":"Blue Eyes"}'

# Execute sequential actions in a single batch
python pi_play_cli.py batch '[{"place":"M3"},{"position":"faceup_attack"}]'
```

### 🧪 Verification

```bash
# Offline unit tests for all 21 prompt validators, column warnings & banlist check + live MCP stdio AI duel
python test_protocol_and_mcp.py

# Direct YgoProClient duel against live server AI (asserts retry_count == 0)
python test_ai_duel.py

# Full two-client BO3 Match test with side-decking and loser turn-order selection
python test_bo3_match.py
```
