# Topic 001：SessionStart 动态能力摘眼罩 — 终版分析报告

[English](REPORT.md) · **简体中文** · [全部报告索引](../README.md) · [返回 README](../../README.zh-CN.md)

> **主题范围**：诊断 Windows 11 默认 Harness 低效根因（`Antigravity App v2.41.1` / `gemini-4-neon-xhigh`），通过零强制规则的 `SessionStart` 动态环境探针消除「最低公分母税」，并在 8 代理完整 SDD 实战中测出下一层真实上限。
>
> **底层英文依据**：[日志黑洞解剖](notes/log-bloat-autopsy.md) · [探针首战验证](notes/session-start-env-probe.md) · [`data/baseline_2026-12-15.json`](data/baseline_2026-12-15.json)
>
> **状态**：`Observing`（首战 8 代理 SDD 强阳性验证完成，2026-12-25 做一周全量样本结案）

---

## 1. 核心战报总览（Executive Scorecard）

| 观测维度 | 调优前基线（224 会话） | 探针后实测（`session-001b` · 8 代理） | 裁决 |
| :--- | :---: | :---: | :--- |
| **PS 5.1 引号 / 解析报错** | `140` 次 | **`0 / 86`** | 仅凭 `SessionStart` 活事实彻底归零 |
| **MSYS2 Python 缺包 / SSL 遮蔽** | `34` 次（`26 + 8`） | **`0 / 86`** | 仅凭实时 PATH 提示彻底归零 |
| **高速检索 `rg` vs `Select-String`** | `0` vs `198`（`0.0%`） | **`10` vs `0`（`100.0%`）** | 零强制规则下 100% 自发切换 |
| **Prefix Cache 命中率 / Compact** | 37 次 Compact | **`89.4%` · `0` 次 Compact** | 零缓存失效 |
| **原始 `.log` 生吞风险** | 单轮吃掉 `108.7K`（`session-001a`） | **待观察（暂未加硬闸）** | 留待数据达标后交由 Topic 002 |
| **多代理重复整读核心文件** | 切片率 `25.2%` | **切片率 `15.7%`**（210 次 / 2.8MB） | 暴露为下一层核心上限 |
| **全员继承 `xhigh` 思考溢价** | — | 1 主 + 7 子折合 **~$24.2** | 暴露为下一层核心上限 |

**一句话结论**：仅靠 `SessionStart` 注入约 **246 tokens 的本机活事实快照**，在不写任何一条强制规矩的前提下，就已经把 Windows Shell / 引号 / PATH / 检索工具摩擦彻底干到了 **0**。环境噪点清零后，真正制约效率与账单的三大硬骨头被精准锁定在：**多代理模型档位路由**、**跨代理重复整读大文件**，以及**未降噪的大日志与冗长单测输出**。

---

## 2. 根因总拆解：默认 Harness 为什么在向深度玩家收税？

### 2.1 最低公分母税（Lowest-Common-Denominator Tax）
商业 Harness 必须保证不懂 `rg`/`fd`/`jq`/Git Bash 的普通用户零报错运行，因此默认工具提示词天然保守（如反复警告不要假设 Windows 上存在 POSIX 工具）。结果懂行的高阶玩家即便本机装满高性能 CLI，依然在默认惯性下多烧轮次、在 PS 5.1 引号上反复摔跤、把上下文耗在笨重检索里。

### 2.2 Harness（~70%）× 模型（~30%）责任划分
结合单轮暴涨解剖（`session-001a`：第 43 步 `247.4K`、第 80 步 `316.4K`）与本机 223 份跨模型会话数据，责任边界非常清晰：

- **Harness 侧缺位（~70%）**：
  - AGY `read_file` 单次上限宽达 800 行 / 46,080 字节，且截断文案直接教唆模型用 `ByteOffset=46080` 继续翻页吞完 155KB 日志；
  - 同机对照组中，即便把 `claude-opus-5-5-high` 放进 AGY，其 `read_file` 切片率也跌至 **1.6%**（125 次几乎全读）——Claude 生态中“克制省步”的体感，很大一部分来自 Claude Code 的 `Read` 硬上限、`GrepTool` 与热缓存 `Microcompact (cache_edits)`；
  - AGY 当前走「全量追加 + 吃满 Prefix Cache + 撞 512K 墙一次性 Compact」路线，运行中不向模型暴露上下文水位。
- **模型侧放大（~30%）**：
  - Gemini 4 Neon 拥有原生 1M 窗口与 95% 折扣 Prompt Cache（$0.15/1M），服务端账本对“少读一点”的惩罚较弱：Terminal-Bench 4.1 上其单 token 价格仅为 GPT-6.3 Astra 的 37.5%（$3/$15 vs $8/$40），单题总花费反而高 **32%**（$5.82 vs $4.40）；
  - Gemini SentencePiece 分词器将**每个阿拉伯数字单独切为 1 个 token**，`core.log` + `llama-server.log` 中的 44,986 个纯数字直接把日志膨胀成约 `1.9 字符/token` 的上下文炸弹（比源码贵近一倍）。

---

## 3. 实验依据摘要（EXP-001 → EXP-002）

1. **日志黑洞解剖与基线冻结（[notes/log-bloat-autopsy.md](notes/log-bloat-autopsy.md)）**：  
   证伪 `session-001a` “视频吃光上下文”的直觉——3 分 51 秒 720p 视频仅占 **26.4K（10.7%）**；真正黑洞是全量生吞两份 `.log`（**108.7K / 44.0%**）与并行整读 12 份源码（**74.4K / 30.1%**）。冻结 224 会话基线（3,865 条命令、12.0% 非零、PS 5.1 引号报错 140 次、MSYS2 Python 报错 34 次、`rg = 0` vs `Select-String/Get-ChildItem = 710`、P90 峰值 `342.6K`、`18.1 tools/user-turn`）。
2. **极简档 A 首战验证（[notes/session-start-env-probe.md](notes/session-start-env-probe.md)）**：  
   仅上线 [`modules/env-probe/session_env_probe.py`](../../modules/env-probe/session_env_probe.py)（~246 tokens，纯文件系统扫描，零硬拦截、零静态教条）。在 55 分钟完整多代理 SDD 实战（`session-001b`，1 主 + 7 子代理，196 轮）中：
   - **8/8 代理**全部成功注入；环境/引号/PATH 报错 **0 / 86**；文本搜索 **100%** 自然切到 `rg`（10 vs 0）；自然使用 10 次 Here-String 与 54 次 `uv`/Anaconda Python。
   - **暴露的下一层上限**：7 个 Worker 全员继承 `xhigh`，总计消耗 3.72M 新输入 + 31.25M 缓存 + 554K 输出（折合 ~$24.2），核心文件被跨代理整读 210 次（2.80 MB，切片率 15.7%），验收阶段 `pytest -v` 触发 3 次超长截断。

---

## 4. 明确否决的方案（反过度工程记录）

| 社区热门方案 | 网上吹捧卖点 | 本主题否决 / 暂缓理由 |
| :--- | :--- | :--- |
| **AGY `Orchestrator`** | Planner + Executor 异构模型分工 | 跨模型交接打断 KV Prefix Cache 复用并增加来回轮次，不省钱也不省心。 |
| **`context-mode` MCP** | 沙箱化工具输出进本地 SQLite FTS5 | 与 AGY 原生 `PostToolUse.overwriteResult` + DreamWiki 重叠，强迫模型弃原生命令改走黑盒 MCP。 |
| **全局常驻 `Serena` / `CodeGraph` MCP** | LSP / 语法树代码图谱导航 | Windows 多语言 LSP 维护重，且常驻 MCP Schema 加重 32.8K 基础预算；十万行以下项目 `rg` + 切片已覆盖 90%。 |
| **Caveman Mode（电报体）** | 压榨模型输出字数 | 省的是占比 <3% 的便宜输出文字，却破坏中文推导清晰度。 |
| **全局透明 `RTK` 改写（暂缓）** | 压缩终端输出 60–90% | Windows PowerShell 5.1 复杂管道下全局改写有误伤风险，待 `PostToolUse` 通用落盘截断评估后再决定是否白名单引入。 |

---

## 5. 结案检查点与后续主题规划

1. **2026-12-25 · 一周全量样本结案回归**：  
   执行 `python auditors/audit_agy.py --compare topics/001-env-probe/data/baseline_2026-12-15.json`，核验跨多类真实任务后的统计收益，并确认 `tools/user-turn` 无新惯性反弹，完成后正式将 Topic 001 归档结案。
2. **后续已落地主题**：
   - **[Topic 002 · `read-fuse`](../002-read-fuse/README.md)**：`PostToolUse.overwriteResult` 物理熔断，对 >20KB 原始日志自动压成结构化摘要，普通源码 100% 直通。
   - **[Topic 004 · `subagent-scalpel`](../004-subagent-scalpel/REPORT.zh-CN.md)**：子代理动态分级路由（`T0–T3`）、`PreToolUse` 物理门禁与零 Token 黑匣子底单。
   - **单二进制工具补齐**：安装 `fd`，彻底淘汰残余的 `Get-ChildItem` 目录扫描。
