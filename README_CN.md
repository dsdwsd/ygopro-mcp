# YGOPro2 纯协议核心与 MCP 服务端 (`ygopro-mcp`)

![Python 3](https://img.shields.io/badge/Python-3.10%2B%20%E4%BB%85%E6%A0%87%E5%87%86%E5%BA%93-3776AB?logo=python&logoColor=white)
![Zero Dependencies](https://img.shields.io/badge/%E4%BE%9D%E8%B5%96-%E9%9B%B6%20pip%20%2F%20%E6%97%A0%E9%9C%80%20DLL-success)
![Protocol](https://img.shields.io/badge/YGOPro%20%E5%8D%8F%E8%AE%AE-0x1362%20%284962%29-blue)
![MCP](https://img.shields.io/badge/MCP-JSON--RPC%202.0%20stdio%20%2B%20HTTP-orange)

**[English](README.md) | 简体中文**

**`ygopro-mcp`** 是一个**纯 Python 3 标准库实现**的 YGOPro / YGOPro2 底层二进制协议客户端、全量决斗状态机引擎、`.yrp` 录像录制/解析器、在线赛事热门卡组导入器与 MCP（Model Context Protocol）服务端，专为大语言模型（LLM）与 AI Agent 打造。**零第三方 `pip` 依赖**，无需安装 Unity、`.NET` 运行时或编译本地 `ocgcore.dll`，开箱即可连接主流 YGOPro 服务器（如 233 服、MyCard 等兼容服）进行单局、AI 练习及完整 BO3 比赛对局。

> [!WARNING]
> **重要提醒：此项目会剧烈消耗 LLM 额度，请在额度充足的情况下谨慎使用！**  
> 单局游戏王对局往往涉及数十至上百轮盘面状态快照、卡面效果检索与连锁时点决策，上下文体积大且调用极其频繁，Token 消耗速度极快。

---

## ✨ 项目特色

1. **纯 Python 3 标准库・真正零外部依赖**
   - 仅依赖 `socket`、`struct`、`sqlite3`、`lzma`、`urllib.request`、`html.parser`、`zipfile`、`threading`、`http.server`、`json` 等内置模块，无需 `pip install` 任何第三方包，无需图形客户端或 C++ 动态库（`ocgcore.dll`），跨平台即拷即用。
2. **原生二进制协议直连与视角归一化状态机**
   - 完整实现 YGOPro / YGOPro2 TCP 协议栈（`CLIENT_VERSION = 0x1362 / 4962`，覆盖 18 种 `CTOS`、22 种 `STOC`、89 种 `GameMessage` 与 23 种 `Query` 掩码，兼容 YGOPro2 / Sibyl 扩展消息与多种数据包变体），内置后台接收线程与 `CTOS_TIME_CONFIRM` 自动心跳保活。
   - **视角自动归一化与常驻残存效果追踪**：无论先攻或后攻，统一映射为 `me` / `opponent` 视角；完整维护房间大厅、LP、回合阶段、全区域卡牌、超量叠放素材、指示物、装备/指向、无效化与苏生限制、当前连锁栈及增量事件日志，并内置 **`lingering_effects` 常驻汇总区**（全量追踪 `PLAYER_HINT` 玩家自肃、`CARD_HINT`/指向赋予抗性如 I：P 莱娜 / 失乐园保护、离场延迟触发如冰剑龙结束阶段破坏、整场决斗自肃如圣王/灵王/魔瞳以及“决斗中1次”已用状态），确保客户端裁剪旧快照后最新盘面依然信息无损。
3. **组合预校验求解器・彻底告别 `MSG_RETRY` 死循环**
   - 针对 LLM 直接输出动作极易触发非法字节流导致服务端返回 `MSG_RETRY` 甚至断线的痛点，完整解码并在本地预校验 **21 种交互提示（Prompt）** 及 BO3 换备响应。
   - **内置数学求解器与逆波兰虚拟机（RPN VM）**：自动预计算同调/仪式等双等级精确与超额凑数（`SelectSum`，精确复刻 `Ocgcore` 最小子集溢出规则）、祭品解放组合（`SelectTribute`），并通过字节码虚拟机解析 `AnnounceCard` 宣言条件直接给出合法候选卡列表，实测 AI 完整对局达成 **`retry_count == 0`**。
4. **低延迟批量动作（`ygo_act_batch`）、安全投降与降噪自动化**
   - 支持在单次工具调用中连续执行确定性操作链（例如：`选格 SelectPlace` → `选表示形式 SelectPosition` → `确认效果 SelectYesNo` → `进战阶` → `宣言攻击`），显著降低多轮 LLM 推理延迟与烧绳超时风险。
   - **智能安全熔断与无损投降**：一旦检测到对手插入连锁（`SelectChain`）或提示不符立即安全停机；升级版 `ygo_surrender`（及 `ygo_act` 内 `{"action":"surrender"}`）会等待服务端结算与 `.yrp` 录像落盘，若服务器规则禁止当前回合投降则完整保留原 `pending_prompt` 防止卡死，并支持一键放弃整场 BO3 比赛。
5. **原生 `.yrp`（`yrp1` / `yrp2`）录像自动录制、LZMA 解码与对手卡组提取**
   - 每局结束（含正常终局、投降结算及 BO3 各小局）自动捕获 `STOC_REPLAY` / `SIBYL_REPLAY` 数据流并保存至 `data/replay/`（同时更新 `_LastReplay.yrp`），生成的标准 `.yrp` 文件可直接放入 YGOPro / YGOPro2 / KoishiPro / MDPro3 客户端图形化回放。
   - 基于标准库 `lzma` 原生解压解析 `yrp1` / `yrp2` 录像头、对战参数、双方昵称、全部操作响应步数，并可直接复盘透视**对局双方（含对手/AI）的完整主卡组与额外卡组明细**，支持一键导出任意玩家卡组为本地 `.ydk`。
6. **在线赛事上位饼图与热门卡组一键获取（`ygoprodeck.com`）**
   - 直连 [YGOPRODeck Top Archetypes](https://ygoprodeck.com/tournaments/top-archetypes/) 实时拉取 TCG / OCG / Master Duel 等赛制最新上位卡组饼图占比，支持按系列名、名次（冠军/四强/八强）、时间窗口检索上位卡表，一键下载主/额外/副卡组保存为本地 `data/deck/*.ydk` 并联动禁卡表体检。
7. **实战战术预警、完整 BO3 备牌局与自带离线数据**
   - 选格阶段自动扫描《无限泡影》纵列风险并注入显式警告；完整支持 BO3 比分追踪、对手明牌累计与基于卡名/卡密的智能换 Side；自带 15,000+ 卡库 `cards.cdb`、`strings.conf`、100+ 期禁卡表与 11 套预置卡组（支持 `YGO_DATA_DIR` 覆盖），同时提供标准 MCP `stdio` 与终端持久化 HTTP 桥接。

## 📂 项目结构

- `ygopro_core/enums.py` — 协议常量与枚举（`CtosMessage`、`StocMessage`、`GameMessage`、`CardLocation`、`CardPosition`、`DuelPhase`、`Query`、`SearchCode`、`CLIENT_VERSION = 4962`）。
- `ygopro_core/card_db.py` — `.cdb` SQLite 卡库、`.ypk`/`.zip` 扩展包、`strings.conf`、`lflist.conf` 与 `.ydk` 读写器；包含 `is_declarable()` 逆波兰求值器与 `check_deck()` 禁卡表校验器。
- `ygopro_core/protocol.py` — TCP 二进制封包/拆包（`[uint16_le len][uint8 id][payload]`）、UTF-16LE 编解码、`CTOS_*` 构造器及多方言兼容的 `STOC_*` / `GameMessage` 解析器。
- `ygopro_core/duel_state.py` — 房间与决斗状态机、21 类 Prompt 解码器、组合求解器、泡影同列检测及二进制响应预校验器。
- `ygopro_core/replay.py` — 纯标准库 `yrp1` / `yrp2` LZMA1 解压器、录像头/卡组/操作流解析器、自动录像保存与 `.ydk` 卡组导出工具。
- `ygopro_core/ygoprodeck.py` — 对接 `ygoprodeck.com/tournaments/top-archetypes/` 的热门上位系列排行、赛事卡表查询与 `.ydk` 自动下载导入模块。
- `ygopro_core/client.py` — 线程安全的 `YgoProClient`，内置心跳保活、自动录像捕获、无损 `surrender()`、BO3 换备构造器、`act_batch()` 与 `wait_for_prompt()`。
- `mcp_server.py` — 标准 MCP JSON-RPC 2.0 `stdio` 服务端（共 18 个工具，自动兼容换行 JSON 与 `Content-Length` 头部帧）。
- `mcp_http_bridge.py` & `pi_play_cli.py` — 可选的本地持久化 HTTP 转 `stdio` 守护桥接服务（默认 `127.0.0.1:19233`）与紧凑盘面格式化 CLI 工具。
- `integrations/pi/ygopro-mcp.ts` — Pi Agent 参考扩展：内置**滑动窗口快照裁剪**（通过 `context` 钩子自动折叠历史旧快照、只保留最新 1 份完整盘面）并默认启用 `YGO_COMPACT_STATE=1`。
- `data/` — 内置卡牌数据库、词条配置、禁卡表、测试扩展包、`replay/` 录像目录与预置 `.ydk` 卡组。

## 🛠️ MCP 工具一览

| 工具名称 | 功能说明 |
| :--- | :--- |
| `ygo_list_decks` | 列出所有可用 `.ydk` 卡组与禁卡表名称，或查看指定卡组的主/额外/副卡组卡牌明细。 |
| `ygo_check_deck` | 按指定 `lflist.conf` 禁卡表校验卡组构筑（主卡组 40–60、额外 ≤15、副卡组 ≤15 及同名卡限额）。 |
| `ygo_search_cards` | 按关键词、卡名、字段、类型、属性、种族、星级检索卡牌，或按 `AnnounceCard` 字节码过滤可宣言卡。 |
| `ygo_top_archetypes` | 从 `ygoprodeck.com/tournaments/top-archetypes/` 获取各赛制热门上位系列饼图排行，或查询指定系列的赛事上位卡组列表。 |
| `ygo_import_online_deck` | 从 `ygoprodeck.com` 下载指定赛事卡组（支持卡组链接/slug 或自动挑选热门上位系列卡表），保存至 `data/deck/*.ydk` 并可选执行禁卡表检查。 |
| `ygo_connect` | 连接 YGOPro 服务器（如 `s1.ygo233.com:233`，密码填 `ai` 进人机房，`M#<房名>` 进 BO3 比赛房），上传卡组、准备并等待首个可操作提示。 |
| `ygo_lobby_action` | 房间大厅操作：`ready`、`not_ready`、`to_duelist`、`to_observer`、`start`、`kick`、`update_deck`。 |
| `ygo_get_state` | 获取当前房间与决斗完整快照（LP、回合、阶段、双方各区域卡牌、当前连锁、`last_replay`、增量事件流及 `pending_prompt`）。 |
| `ygo_wait_for_prompt` | 带超时阻塞等待下一个需要玩家决策的 `pending_prompt`、换备阶段或决斗结束。 |
| `ygo_act` | 对当前 `pending_prompt` 进行本地合法性校验并提交响应（亦支持传入 `{"action":"surrender"}`），可选等待下一提示返回。 |
| `ygo_act_batch` | 在单次调用中按序提交多步动作；遇对手连锁、提示不匹配或决斗结束时自动安全中断。 |
| `ygo_configure` | 动态调整自动化与精简策略：`auto_trivial`、`auto_random_rps`、`auto_select_tp`、`auto_pass_chain`、`auto_forced_chain`、`auto_save_replay`、`compact_state`。 |
| `ygo_chat` | 向房间/对手发送 UTF-16LE 聊天消息（或人机房指令）。 |
| `ygo_surrender` | 安全发起投降并等待 `.yrp` 录像捕获及终局/换备结算；支持自定义录像保存名及整场 BO3 弃权。 |
| `ygo_list_replays` | 列出当前会话捕获的录像以及 `data/replay/` 目录下已保存的所有 `.yrp` 录像摘要。 |
| `ygo_parse_replay` | 解压并解析 `.yrp`（`yrp1`/`yrp2`）录像：查看规则参数、双方昵称、双方完整主/额外卡组构筑与操作步数，并支持将任意玩家卡组导出为 `.ydk`。 |
| `ygo_save_replay` | 将当前会话捕获的对局录像另存为 `data/replay/<filename>.yrp`。 |
| `ygo_disconnect` | 安全关闭底层 Socket 连接与后台接收线程。 |

## 🚀 快速开始

### 1. 标准 MCP 客户端接入（Claude Desktop / Cursor / Windsurf 等）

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

> 如需加载外部 YGOPro / YGOPro2 客户端目录（包含自定义卡图扩展包 `.ypk` 或最新卡库），可在环境变量中设置 `YGO_DATA_DIR` 覆盖默认的 `./data` 目录。设置 `YGO_COMPACT_STATE=1`（或调用 `ygo_configure({"compact_state": true})`）可精简墓地/除外/额外区重复字段；`ygo_wait_for_prompt` 在省略 `since_event_id` 时会自动从上次快照游标增量续接。

### 2. Pi Agent 集成（滑动窗口快照裁剪 & 终局自动对账）

将 `integrations/pi/ygopro-mcp.ts` 放入 Pi 扩展目录（`~/.pi/agent/extensions/`）。默认开启**仅保留最新盘面模式**：通过 Pi 的 `context` 钩子在每次请求模型前将历史旧快照折叠为 1 行极简摘要（同时依赖 `duel.lingering_effects` 保留场外/延迟/自肃/决斗中1次/回合计数状态）。需要完整回溯时可随时通过 `/ygopro memory full`（或 `/ygopro prune off`、环境变量 `YGO_KEEP_ALL_SNAPSHOTS=1`、或 `ygo_configure({"keep_all_snapshots": true})`）切回**完全记住全部历史快照**，再用 `/ygopro memory latest` 切回省 Token 模式。

**终局自动对账（默认开启）**：只要本局使用过“仅保留最新盘面”模式，工具层会在内存中持续保留本局全量回合事件时间线与各回合 `lingering_effects`；对局结束时服务端自动校验本局动作与录像双方卡组（`reconcile_report`），扩展端将完整时间线与对账单合并附上 `[AUTO-RECONCILE CHECK]` 提示词，促使 Agent 从头到尾对比两份内容，一旦对不上立即自动修代码并补测试。可通过 `/ygopro reconcile on|off` 或 `ygo_configure({"auto_reconcile": false})` 开关。

### 2. 终端 Agent 持久化 HTTP 桥接与 CLI 模式（可选）

对于每次通过独立 Shell 命令调用工具的终端型 Agent，可先启动本地 HTTP 桥接守护进程以保持长连接：

```bash
# 后台启动持久化桥接服务（默认监听 127.0.0.1:19233）
python mcp_http_bridge.py 19233

# 获取最新禁卡表环境热门上位系列排行，并一键导入第一名上位卡组到本地 data/deck/
python pi_play_cli.py call ygo_top_archetypes '{"format":"TCG","timeframe":"Banlist","limit":5}'
python pi_play_cli.py call ygo_import_online_deck '{"format":"TCG","timeframe":"Banlist","save_deck_name":"MetaTop1"}'

# 连接 233 服 AI 房对局、投降保存录像，并解析复盘双方完整卡组
python pi_play_cli.py call ygo_connect '{"host":"s1.ygo233.com","port":233,"password":"ai","deck_name_or_path":"Blue Eyes"}'
python pi_play_cli.py call ygo_surrender '{"save_replay_name":"my_duel"}'
python pi_play_cli.py call ygo_parse_replay '{"replay_name_or_path":"my_duel.yrp"}'
```

## 🧪 测试与验证

```bash
# 离线测试全 21 类 Prompt 解码/预校验器、泡影纵列预警、禁卡表检查 + 在线 MCP stdio 人机联调
python test_protocol_and_mcp.py

# 实测 YGOPRODeck 热门上位卡组导入 + 打完一回合后投降 + .yrp 录像解码与对手卡组导出
python test_replay_and_meta.py

# 直连 s1.ygo233.com:233 与服务端 AI 进行实战对局（断言全程 retry_count == 0）
python test_ai_duel.py

# 启动双 MCP 进程在服务器进行完整 BO3 Match 对局、跨局换 Side 与败者选先后攻验证
python test_bo3_match.py
```
