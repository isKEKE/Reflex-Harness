# Topic 001：SessionStart 动态能力摘眼罩 — 终版分析报告

[English](REPORT.md) · **简体中文** · [全部报告索引](../README.md) · [返回 README](../../README.zh-CN.md)

> **主题范围**：诊断 Windows 默认 Harness 低效根因（`Antigravity App v2.41.1` / `gemini-4-neon-xhigh`），通过零强制规则的 `SessionStart` 动态环境探针消除「最低公分母税」，并在 14 天、437 场真实会话的 `--compare` 队列回归中完成长期验证。
>
> **底层依据**：[日志黑洞解剖](notes/log-bloat-autopsy.md) · [探针首战验证](notes/session-start-env-probe.md) · [`data/baseline_2026-12-15.json`](data/baseline_2026-12-15.json) · [`data/compare_2026-12-29.json`](data/compare_2026-12-29.json)
>
> **状态**：`Validated`（`2026-12-29` 完成 14 天 437 会话 `--compare` 队列结案验证，零新惯性反弹）

---

## 1. 核心战报总览（Executive Scorecard）

| 观测维度 | 调优前基线（`224` 会话） | 首战实测（`session-001b` · 8 代理） | 14 天全量 `--compare`（`437` 会话） | 裁决 |
| :--- | :---: | :---: | :---: | :--- |
| **探针覆盖率** | `0 / 224`（`0.0%`） | `8 / 8`（`100.0%`） | **`437 / 437`（`100.0%`）** | 全量生效 + 压缩后自动恢复 |
| **反新惯性（`tools / user-turn`）** | `18.10` | — | **`15.00`**（`-17.1%`） | 零新惯性税，每轮所需步数显著下降 |
| **命令非零失败率** | `12.0%`（`463 / 3,865`） | — | **`8.3%`**（`412 / 4,968`，`-3.7 pp`） | 跨多类真实任务持续下降 |
| **PS 5.1 引号 / 解析报错** | `140`（`3.62%` / 命令） | `0 / 86` | **`70`**（`1.41%` / 命令，单命令报错率 `-61.1%`） | 自然采用 Here-String **`839×`** |
| **MSYS2 Python 缺包 / SSL 遮蔽** | `26` 缺包 + `8` SSL | `0 / 86` | **`7` 缺包 + `0` SSL**（`uv` **`154×`**） | SSL 报错归零，缺包率下降 `79%` |
| **高速检索 `rg` vs `Select-String`** | `0` vs `198`（`0.0%`） | `10` vs `0`（`100.0%`） | **`320` vs `76`（`80.8%`）**（`fd`: `0 → 24`） | 零强制规则下高比例自发切换 |
| **上下文峰值 P90 / `>= 300K` 占比** | `342.6K` / `15.2%` | `0` Compact（缓存 `89.4%`） | **`303.4K`（`-11.4%`）/ `10.3%`（`-4.9 pp`）** | 437 会话长尾膨胀明显回落 |

**一句话结论**：仅靠 `SessionStart`（及每次 `CHECKPOINT` 压缩后）注入极薄的**本机活事实快照**，在不写任何一条强制规矩的前提下，就在 14 天 437 场真实会话中把命令失败率压低 **3.7 pp**（`12.0% → 8.3%`）、PS 5.1 引号报错率砍掉 **61%**、Python SSL 报错彻底归零（`8 → 0`）、文本检索自然切到 **`rg` 80.8%**（`0 → 320`），同时 **`tools/user-turn` 从 `18.1` 降至 `15.0`（`-17.1%`）**——用大样本硬数据证明零新惯性代价。

---

## 2. 根因总拆解：默认 Harness 为什么在向深度玩家收税？

### 2.1 最低公分母税（Lowest-Common-Denominator Tax）
商业 Harness 必须保证不懂 `rg`/`fd`/`jq`/Git Bash 的普通用户零报错运行，因此默认工具提示词天然保守（如反复警告不要假设 Windows 上存在 POSIX 工具）。结果懂行的高阶玩家即便本机装满高性能 CLI，依然在默认惯性下多烧轮次、在 PS 5.1 引号上反复摔跤、把上下文耗在笨重检索里。

### 2.2 Harness 侧与模型侧责任划分
结合单轮暴涨解剖（`session-001a`：第 43 步 `247.4K`、第 80 步 `316.4K`）与本机 223 份跨模型会话数据，可定性区分 Harness 缺位（主因）与模型行为放大（次因）：

- **Harness 侧缺位（主因）**：
  - AGY `read_file` 单次上限宽达 800 行 / 46,080 字节，且截断文案直接教唆模型用 `ByteOffset=46080` 继续翻页吞完 155KB 日志；
  - 同机对照组中，即便把 `claude-opus-5-5-high` 放进 AGY，其 `read_file` 切片率也跌至 **1.6%**（125 次几乎全读）——Claude 生态中“克制省步”的体感，很大一部分来自 Claude Code 的 `Read` 硬上限、`GrepTool` 与热缓存 `Microcompact (cache_edits)`；
  - AGY 当前走「全量追加 + 吃满 Prefix Cache + 撞 512K 墙一次性 Compact」路线，运行中不向模型暴露上下文水位。
- **模型侧放大（次因）**：
  - Gemini 4 Neon 拥有原生 1M 窗口与 95% 折扣 Prompt Cache（\$0.15/1M），服务端账本对“少读一点”的惩罚较弱：Terminal-Bench 4.1 上其单 token 价格仅为 GPT-6.3 Astra 的 37.5%（\$3/\$15 vs \$8/\$40），单题总花费反而高 **32%**（\$5.82 vs \$4.40）；
  - Gemini SentencePiece 分词器将**每个阿拉伯数字单独切为 1 个 token**，`core.log` + `llama-server.log` 中的 44,986 个纯数字直接把日志膨胀成约 `1.9 字符/token` 的上下文炸弹（比源码贵近一倍）。

---

## 3. 实验依据摘要（解剖 → 首战 → 14 天全量回归）

1. **日志黑洞解剖与基线冻结（[notes/log-bloat-autopsy.md](notes/log-bloat-autopsy.md)）**：  
   证伪 `session-001a` “视频吃光上下文”的直觉——3 分 51 秒 720p 视频仅占 **26.4K（10.7%）**；真正黑洞是全量生吞两份 `.log`（**108.7K / 44.0%**）与并行整读 12 份源码（**74.4K / 30.1%**）。冻结 224 会话基线（3,865 条命令、12.0% 非零、PS 5.1 引号报错 140 次、MSYS2 Python 报错 34 次、`rg = 0` vs `Select-String/Get-ChildItem = 710`、P90 峰值 `342.6K`、`18.1 tools/user-turn`）。
2. **极简档 A 首战验证（[notes/session-start-env-probe.md](notes/session-start-env-probe.md)）**：  
   仅上线 [`modules/env-probe/session_env_probe.py`](../../modules/env-probe/session_env_probe.py)（纯文件系统扫描，零硬拦截、零静态教条）。在 55 分钟完整多代理 SDD 实战（`session-001b`，1 主 + 7 子代理，196 轮）中：**8/8 代理**全部注入；环境/引号/PATH 报错 **0 / 86**；文本搜索 **100%** 自然切到 `rg`（10 vs 0）；自然使用 10 次 Here-String 与 54 次 `uv`/完整 Python。
3. **14 天 437 会话全量回归（[`data/compare_2026-12-29.json`](data/compare_2026-12-29.json)）**：  
   执行 `python auditors/audit_agy.py --compare topics/001-env-probe/data/baseline_2026-12-15.json` 汇总 `437` 场部署后真实会话（`1,575` 轮用户输入、`23,624` 次工具调用、`4,968` 条终端命令）：
   - `tools/user-turn`：`18.1 → 15.0`（`-3.1`，确认零新惯性反弹）；
   - `cmd_fail_pct`：`12.0% → 8.3%`（`-3.7 pp`）；`py_ssl_errs`：`8 → 0`；`py_module_errs`：`26 → 7`；在命令总量增加 `28.5%` 的前提下 `ps_quote_errs` 仍从 `140` 降至 `70`（`here_string_py = 839` vs `py_dash_c = 109`）；
   - `rg`：`0 → 320` 对比 `Select-String`：`198 → 76`（`rg` 占比 `80.8%`）；窗口末期补装 `fd` 后立即录得 `24` 次自然采用；
   - `ctx_p90`：`342,601 → 303,440`（`-39,161` tokens）；`>= 300K` 高水位会话占比从 `15.2%` 降至 `10.3%`（`-4.9 pp`）。
   - *注*：`Get-ChildItem` 在 `2026-12-27` 安装 `fd` 前仍累计 `654` 次，装齐 `fd` 后已开始自然迁移。

---

## 4. 明确否决的方案（反过度工程记录）

| 社区热门方案 | 网上吹捧卖点 | 本主题否决 / 暂缓理由 |
| :--- | :--- | :--- |
| **AGY `Orchestrator`** | Planner + Executor 异构模型分工 | 跨模型交接打断 KV Prefix Cache 复用并增加来回轮次，不省钱也不省心。 |
| **`context-mode` MCP** | 沙箱化工具输出进本地 SQLite FTS5 | 与 AGY 原生 `PostToolUse.overwriteResult` + DreamWiki 重叠，强迫模型弃原生命令改走黑盒 MCP。 |
| **全局常驻 `Serena` / `CodeGraph` MCP** | LSP / 语法树代码图谱导航 | Windows 多语言 LSP 维护重，且常驻 MCP Schema 加重 32.8K 基础预算；十万行以下项目 `rg` + 切片已覆盖 90%。 |
| **Caveman Mode（电报体）** | 压榨模型输出字数 | 省的是占比 <3% 的便宜输出文字，却破坏中文推导清晰度。 |
| **改道/人用 CLI（`es.exe`/`yt-dlp`/`markitdown`/`ast-grep`/`magick`/`duckdb`/`pwsh`/`lazygit`）** | 大而全工具箱 | 语料稀疏、引号地狱或“锤子效应”改道陷阱；通过 `FORBIDDEN_TOOLS` 硬排除。 |
| **全局透明 `RTK` 改写（暂缓）** | 压缩终端输出 60–90% | Windows PowerShell 5.1 复杂管道下全局改写有误伤风险，暂缓全局引入。 |

---

## 5. 模块加固与后续专题进展

1. **`env-probe` 两项增强已落地（`session_env_probe.py`）**：
   - 过滤 Windows `WindowsApps` 下的 0 字节假可执行别名（`_is_windowsapps_zero_byte_alias` / `_which_real`），命中 0 字节存根时自动回退至 `PATH` 后续真实二进制；
   - 按 **L0 Push（极简高杠杆无头/CLI 非 PATH 白名单，上限 6 项）+ L1 Pull（按需读取的本地应用清册 JSON）**补齐非 PATH 已装软件的轻量去盲能力，并设 `FORBIDDEN_TOOLS` 硬围栏（实测总注入增量严控在 `~90` tokens 以内）。
2. **后续专题实证状态**：
   - **[Topic 002 · `read-fuse`](../002-read-fuse/REPORT.zh-CN.md)**：`Validated`（425 场部署后会话直通率 `98.58%`，114 次熔断平均体积压缩 `-96.1%`）；
   - **[Topic 004 · `subagent-scalpel`](../004-subagent-scalpel/REPORT.zh-CN.md)**：业务子代理 `default/inherit` 由 `86.4% → 0.0%`，队列审计抓出的字节扫描泄漏已以结构化记录判定根治，待部署后复验。
