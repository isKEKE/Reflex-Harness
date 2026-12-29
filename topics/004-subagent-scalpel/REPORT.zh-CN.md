# Topic 004 · Subagent Scalpel（手术刀式子代理动态路由、门禁与黑匣子底单）

[English](REPORT.md) · **简体中文** · [全部专题索引](../README.md) · [返回 README](../../README.zh-CN.md) · [底层基线记录](notes/baseline.md) · [模块源码](../../modules/subagent-scalpel/)

> **定位**：在不引入重型常驻 Swarm、不牺牲上下文洁净度、不偷烧算力额度的前提下，将 Subagent 升级为 `Reflex-Harness` 体系里的**自动手术刀**，并根治“只回传结论导致中间证据丢失 / 半真半假级联污染”的顽疾。
>
> **底层依据**：[`data/subagent_baseline_2026-12-25.json`](data/subagent_baseline_2026-12-25.json) · [`data/compare_2026-12-29.json`](data/compare_2026-12-29.json) · [`auditors/audit_subagents.py`](../../auditors/audit_subagents.py) · [`tests/test_subagent_scalpel.py`](../../tests/test_subagent_scalpel.py)
>
> **状态**：`Routing Validated · Leak Fix Pending Post-Deploy Re-Audit`（`2026-12-29` 已完成部署后 4 天 `121` 会话 `--compare` 回归：业务子代理默认旗舰裸奔率 **`86.4% → 0.0%`**；同轮审计抓出的子代理字节误检泄漏与审计脚本空目录崩溃已全部根治并锁入回归测试，待同步上线后复验泄漏归零）。

---

## 一、Before vs. After 实证对照（`538` 历史基线 vs. `121` 部署后会话）

通过 `python auditors/audit_subagents.py --compare topics/004-subagent-scalpel/data/subagent_baseline_2026-12-25.json --save-compare topics/004-subagent-scalpel/data/compare_2026-12-29.json` 采集部署前后全量对比（[`data/compare_2026-12-29.json`](data/compare_2026-12-29.json)）：

| 观测维度 | 调优前基线（`538` 会话 · `2026-12-25`） | 部署后队列（`121` 会话 · `2026-12-29`） | 变化与裁决 |
| :--- | :---: | :---: | :--- |
| **业务子代理调用（非 browser/生图）** | `81` 次 | `42` 次（`22` 场编排会话） | 真实生产编排样本 |
| **默认省略 / `inherit` 裸奔率** | `70 / 81`（`86.4%`） | **`0 / 42`（`0.0%`）** | **`-86.4 pp`** — 彻底消灭隐式 `xhigh` 溢价 |
| **显式轻量 / MoE 路由率（`Helium`）** | `11 / 81`（`13.6%`，`0` 次 Helium） | **`17 / 42`（`40.5%`，`17` 次 Helium）** | **`+26.9 pp`** — `Helium` MoE 档位稳定启用 |
| **显式旗舰努力档（`Neon High`）** | `0 / 81`（`0.0%`） | **`25 / 42`（`59.5%`）** | 精确分级生效；禁模 `Carbon` 触发 **`0`** 次 |
| **子代理写盘落果率** | `60 / 80`（`75.0%`） | **`37 / 42`（`88.1%`）** | **`+13.1 pp`** |
| **超长散文返流（`>= 6,000` 字符）** | `21 / 80`（`26.3%`，最高 `19,177` 字符） | **`2 / 42`（`4.8%`，最高 `21,592` 字符）** | **`-21.5 pp`**（残余 `2` 例均来自只读 `research`） |
| **主会话黑匣子底单激活会话** | `0` | **`20`**（`20 / 22` 编排主会话） | 零 Token 测谎底单全面生效 |
| **子代理隔离 · L0 个人记忆泄漏** | `138 / 229`（`60.3%`） | **`0 / 60`（`0.0%`）** | 个人记忆零泄漏进子代理 |
| **子代理隔离 · 路由/黑匣子误注入** | `0 / 229` | **`11 / 60`（`18.3%`）** *（修复前窗口）* | **实弹抓出活体 Bug**（字节扫描误判），已根治待上线复验 |
| **审计脚本空脑目录容错** | 抛 `FileNotFoundError` 崩溃 | **优雅跳过 `2` 个空目录（`0` 崩溃）** | 已加固并计入 `skipped_missing_transcript` |

---

## 二、四块极薄组件与职责边界（全标准库 Python，零依赖）

1. **活配置真相源 · `model_policy.json`**（模板见 [`modules/subagent-scalpel/model_policy.example.json`](../../modules/subagent-scalpel/model_policy.example.json)，本机活文件位于 `~/.gemini/config/subagent-scalpel/model_policy.json`）  
   - 将**决策逻辑**与**具体模型名 / 推理档位 / 平台差异**彻底解耦，内置 `agy` / `codex` / `pi` / `claude-code` 四段映射。
   - **当前 AGY 默认映射**：
     - **`T0_fast_exec`**：`Gemini Helium (Low)` — 确定性执行、编译、同步、机械转换（有客观退出码/Schema 裁判）
     - **`T1_moe_scout`**：`Gemini Helium (Medium)` — MoE 侦察兵、Map 粗筛、清晰 Spec 下的有界编辑（配黑匣子底单防漏查）
     - **`T1_moe_deep`**：`Gemini Helium (High)` — 较大规模有界重构、多文件结构化扫描（不碰开放审美/疑难排障）
     - **`T2_flagship`**：`Gemini Neon (High)` — 标准旗舰主力：复杂模块设计、高密度多模态考据、逆向证伪（省掉 `XHigh` 溢价）
     - **`T3_flagship_max`**：`Gemini Neon (XHigh)` — 顶格天花板：艺术探索/风格母本、高歧义顶层架构、顽固尾部排障
     - **硬黑名单 `banned`**：`Gemini Carbon*`、`Orchestrator (Carbon)`（Google 多倍配额消耗 Bug，物理封杀）
2. **主脑活路由与自动触发反射 · [`modules/subagent-scalpel/subagent_router_probe.py`](../../modules/subagent-scalpel/subagent_router_probe.py)**（`PreInvocation`，脚本实测 **`2,219 chars` / `~554 tokens`**，每压缩周期仅注入 1 次）  
   - *Token 实测口径说明*：运行 `python modules/subagent-scalpel/subagent_router_probe.py --harness agy --inspect` 实测 `<subagent_model_routing>` 实际注入块为 **`2,219 chars`（按 4 chars/tok 计 `~554 tokens`）**；早期跨仓文档记录的 `2,336 chars` / `~584 tok` 系误把 `--inspect` 终端输出自带的两行诊断头（`# Policy:` 与 `# Harness:`）一并计入所致；而 AGY 运行时外层 `<SYSTEM_MESSAGE>` 包装后落盘总长为 `2,464 chars`（`~616 tok`）。
   - AGY `SessionStart` 返回 `{}`；`PreInvocation` 严格校验 Hook 协议层 `lastUserInput` 或转写顶层结构化 JSON 记录 `type == "USER_INPUT"`（彻底弃用原始字节子串扫描），仅在人类主会话首轮与每次主 `CHECKPOINT` 压缩后注入 `<subagent_model_routing>`。
   - **被动模型漂移提醒（0 模型 Token）**：发现不在 `known_observed_models` 里的新模型时，通过 `metadata.user_markdown` 弹一行提醒，**绝不自动盲切**到未验证的新版本。
3. **发射前物理门禁 · [`modules/subagent-scalpel/subagent_gate.py`](../../modules/subagent-scalpel/subagent_gate.py)**（`PreToolUse`，`matcher: "invoke_subagent"`）  
   - **硬拦黑名单（`deny`）**：命中 `banned`（如 Carbon）跨所有子代理类型直接封杀；
   - **禁省略 `Model`（`deny`）**：业务子代理必须显式填 `Model`，彻底消灭 86.4% 惯性默认旗舰（`browser` / `image-generator` 直通）；
   - **钱包护栏（`ask`）**：`T0/T1`（Helium/Hydrogen/flash）静默全自动放行；同一波次并发拉起 **`>= 3` 路 `T2/T3` 旗舰**时触发 AGY 原生确认弹窗；
   - **只读倒灌护栏（`ask`）**：并发 `>= 3` 路无字数上限的只读 `research` 子代理时弹窗提醒改用落盘模式。
4. **零 Token 测谎底单与 260K 卸荷信号 · [`modules/subagent-scalpel/subagent_blackbox.py`](../../modules/subagent-scalpel/subagent_blackbox.py)**（`PreInvocation`，`< 2 ms` 快路径）  
   - 同样基于结构化 `type == "USER_INPUT"` 与协议层 `lastUserInput` 严格隔离人类主会话；每当子代理回传（`sender=<child-uuid>`），纯本地扫描子日志并向主会话附 `<subagent_blackbox_index>`（真实模型、Token、读写覆盖、客观红灯与 `rg -n` 钻取路径）。
   - 主会话处于 **260K–440K（Context Rot 期）** 时每周期触发一次 1 行 `<context_pressure_signal>`，提示优先把脏活甩给 `T0/T1` 子代理。

---

## 三、队列审计暴露并根治的两处真实缺陷

1. **跨边界字节扫描误检泄漏（部署后 4 天窗口内 `11 / 60` 子代理中招）**：  
   - **根因**：旧版 `subagent_router_probe.py` 与 `subagent_blackbox.py` 用 `b'"USER_INPUT"' in raw or b"<USER_REQUEST>" in raw` 扫描原始转写字节；只要子代理在 `GENERIC` 工具输出或 `PLANNER_RESPONSE` 工具参数里读到上述字面量（如审计源码或 `rg` 检索转写），就会被误判为人类主会话，同时误注入 `<subagent_model_routing>` 与 `<subagent_blackbox_index>`（11 例全部确认为 0 条真实 `USER_INPUT` 的子代理）。
   - **根治**：改为结构化 JSONL 顶层记录类型判定（`isinstance(obj, dict) and obj.get("type") == "USER_INPUT"`）+ 完整开闭标签校验，并在 [`tests/test_subagent_scalpel.py`](../../tests/test_subagent_scalpel.py) 中锁死回归测试。
2. **审计器空脑目录崩溃与底单计数串台**：  
   - **根因**：`audit_subagents.py` 未捕获缺失 `transcript.jsonl` 的空目录 `OSError`/`FileNotFoundError`，且仅按开标签 `<subagent_blackbox_index>` 统计导致把 `<subagent_model_routing>` 正文里的引用误算进 `blackbox_active_sessions`。
   - **根治**：目录枚举全程 `try/except OSError` 优雅跳过并计入 `skipped_missing_transcript`；要求完整底单标记且仅计人类主会话进 `blackbox_active_sessions`，子代理误注入单列为 `hook_telemetry_in_children.blackbox_leaks`。

---

## 四、日常热维护与复查命令

直接编辑 `~/.gemini/config/subagent-scalpel/model_policy.json` 即可秒级热更新模型档位或禁模黑名单，无需改代码或重启。复查回归命令：

```powershell
# 1. Subagent 专项前后对比并落盘聚合快照
python .\auditors\audit_subagents.py --compare .\topics\004-subagent-scalpel\data\subagent_baseline_2026-12-25.json --save-compare .\topics\004-subagent-scalpel\data\compare_2026-12-29.json

# 2. 核验路由块精确字符/Token 口径
python .\modules\subagent-scalpel\subagent_router_probe.py --harness agy --inspect

# 3. 回归防新惯性检验（确认 tools/user-turn 无回落）
python .\auditors\audit_agy.py --compare .\topics\001-env-probe\data\baseline_2026-12-15.json
```
