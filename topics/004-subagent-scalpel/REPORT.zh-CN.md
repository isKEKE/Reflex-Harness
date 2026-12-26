# Topic 004 · Subagent Scalpel（手术刀式子代理动态路由、门禁与黑匣子底单）

[全部专题索引](../README.md) · [返回 README](../../README.zh-CN.md) · [底层基线记录](notes/baseline.md) · [模块源码](../../modules/subagent-scalpel/)

> **定位**：在不引入重型常驻 Swarm、不牺牲上下文洁净度、不偷烧算力额度的前提下，将 Subagent 升级为 `Reflex-Harness` 体系里的**自动手术刀**，并根治“只回传结论导致中间证据丢失 / 半真半假级联污染”的顽疾。
>
> **状态**：`Experimental · Early Deploy`（538 会话基线已冻结、模块与单测已上线，**尚未完成完整周期的实战前后归因验证**；预计运行一周后用 `audit_subagents.py --compare` 补齐实证数据）。

---

## 一、538 场历史会话基线（为什么要动这把刀）

通过 [`auditors/audit_subagents.py`](../../auditors/audit_subagents.py) 对本机全量 538 份 AGY 会话日志冻结基线（[`data/subagent_baseline_2026-12-25.json`](data/subagent_baseline_2026-12-25.json)），暴露出四组硬数据：

- **86.4% 默认旗舰裸奔**：81 次业务型子代理（排除 `browser` 与生图）中，**70 次（86.4%）省略 `Model` 或直接 `inherit`**，把主会话 `XHigh` 溢价直接带进确定性编译与运维；显式指定旗舰努力档（如 `Neon High` vs `XHigh`）为 **0 次**，高性价比 MoE 模型 **Helium** 利用率为 **0%**。
- **48.8% 存在隐藏内部报错**：80 个业务子代理里，有 **39 个（48.8%）**在内部执行时踩过非零退出码或工具报错——若子代理口头总结时轻描淡写带过，主会话完全盲区。
- **返流反污染与冷启动地板**：21 次子代理回传超过 6,000 字符（最高 **19,177 字符**，典型来自只读 `research` 无法落盘导致散文倒灌主窗）；而最轻的子代理冷启动地板中位数高达 **33,642 fresh input tokens**（说明 `<= 3` 步小活乱开子代理必亏）。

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
2. **主脑活路由与自动触发反射 · [`modules/subagent-scalpel/subagent_router_probe.py`](../../modules/subagent-scalpel/subagent_router_probe.py)**（`PreInvocation`，~554 tokens，每压缩周期仅注入 1 次）  
   - AGY `SessionStart` 返回 `{}`，确保 **0% 泄漏到子代理**；仅在人类主会话首轮与每次主 `CHECKPOINT` 压缩后注入 `<subagent_model_routing>`。
   - 显式声明用户已授权的精确 `(Model, Effort)` 列表（解锁 AGY `invoke_subagent` 的精确模型+推理档位参数），并内嵌四条自动派发触发器、并发阶梯、与承重墙 `O(1)` 抽检纪律。
   - **被动模型漂移提醒（0 模型 Token）**：发现不在 `known_observed_models` 里的新模型时，通过 `metadata.user_markdown` 弹一行提醒，**绝不自动盲切**到未验证的新版本（防止 GPT-6.2 翻车类事故）。
3. **发射前物理门禁 · [`modules/subagent-scalpel/subagent_gate.py`](../../modules/subagent-scalpel/subagent_gate.py)**（`PreToolUse`，`matcher: "invoke_subagent"`）  
   - **硬拦黑名单（`deny`）**：命中 `banned`（如 Carbon）跨所有子代理类型直接封杀；
   - **禁省略 `Model`（`deny`）**：业务子代理必须显式填 `Model`，彻底消灭 86.4% 惯性默认旗舰（`browser` / `image-generator` 直通）；
   - **钱包护栏（`ask`）**：`T0/T1`（Helium/Hydrogen/flash）静默全自动放行；同一波次并发拉起 **`>= 3` 路 `T2/T3` 旗舰**时触发 AGY 原生确认弹窗；
   - **只读倒灌护栏（`ask`）**：并发 `>= 3` 路无字数上限的只读 `research` 子代理时弹窗提醒改用落盘模式。
4. **零 Token 测谎底单与 260K 卸荷信号 · [`modules/subagent-scalpel/subagent_blackbox.py`](../../modules/subagent-scalpel/subagent_blackbox.py)**（`PreInvocation`，`< 2 ms` 快路径）  
   - 每当子代理回传（`sender=<child-uuid>`），纯本地扫描子日志并向主会话附 `<subagent_blackbox_index>`：展示**真实模型与 Token 花费、实际读过的文件/媒体、写盘文件、客观红灯标记**（`HIDDEN_ERRORS` 附精确报错步号、`ZERO_TOOL_GROUNDING`、`LIGHT_MODEL_NO_DISK_ARTIFACT`、`BLOAT_REPLY`）以及指向 `transcript_full.jsonl` 的 `rg -n` 钻取路径。
   - 主会话处于 **260K–440K（Context Rot 期）** 时每周期触发一次 1 行 `<context_pressure_signal>`，提示优先把脏活甩给 `T0/T1` 子代理（440K 以上交给 `compaction_unblind.py`）。

---

## 三、日常热维护：如何 10 秒换新模型 / 拉黑毒模型

直接编辑 `~/.gemini/config/subagent-scalpel/model_policy.json`（或让 Agent 帮改），**无需改任何代码、Rule 或重启服务，下一轮新会话立即热生效**：

- **升级同档新模型**：只改 `harnesses.agy.tiers.<tier>.model` 那 1 行，并把新模型 ID 补进 `known_observed_models`。
- **紧急拉黑翻车模型**：往 `harnesses.<name>.banned` 追加一条 `{"pattern": "...", "reason": "..."}`，门禁立即 100% 物理拦截。
- **切到 Codex / Pi / Claude Code**：复用同一份 `model_policy.json`，启动参数改 `--harness codex` / `--harness pi` / `--harness claude-code` 即可。

---

## 四、下周复查清单（Review Runbook）

运行一周真实工作流后，用以下三条命令做客观 Before / After 回归：

```powershell
# 1. Subagent 专项前后对比（核心看 default/inherit 降幅、Helium 启用率、>=6K 返流与黑匣子覆盖）
python .\auditors\audit_subagents.py --compare .\topics\004-subagent-scalpel\data\subagent_baseline_2026-12-25.json

# 2. 抽查某场重点会话的全部子代理实际路由与花费
python .\auditors\audit_subagents.py --session <conversation-uuid>

# 3. 回归防新惯性检验（确认缓存命中率与 tools/user-turn 无回落）
python .\auditors\audit_agy.py --compare .\topics\001-env-probe\data\baseline_2026-12-15.json
```

**重点审视的 4 个调优旋钮**：
1. `subagent_gate.py` 禁省略 `Model` 引发的重试是否极少且快速收敛，还是出现无谓摩擦？
2. `T0 = Gemini Helium (Low)` 与 `T1 = Gemini Helium (Medium/High)` 在真实编译、代码扫描与粗筛中的质量与速度表现如何？是否有场景需要微调档位？
3. `subagent_blackbox.py` 的红灯标记（尤其 `HIDDEN_ERRORS` 与 `LIGHT_MODEL_NO_DISK_ARTIFACT`）是否真正帮你拦住过“半真半假”污染？
4. 若某项指标无正收益或带来步数膨胀，直接改 `model_policy.json` 参数或回滚 `hooks.json` 里的 `subagent-scalpel` 段落即可一键还原。
