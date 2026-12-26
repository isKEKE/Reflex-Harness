# Topic 003：512K 压缩尸检、防失忆恢复与 440K 跑道预警（`compaction-unblind`）

[全部专题索引](../README.md) · [返回 README](../../README.zh-CN.md) · [模块源码](../../modules/compaction-unblind/)

> **主题范围**：对 11 场真实长会话（`1,865` 轮模型调用、`6` 次 `512K` 真实 Compaction 日志）做 X 光尸检，量化上下文压缩后的信息蒸发、原生摘要挤兑、实体半衰期与「1 轮盲飞陷阱」，并落地零语义猜谜的 `compaction_unblind.py` 与 0 Token `440K` 跑道预警。  
> **状态**：`Active`（已部署并覆盖 [`tests/test_compaction_unblind.py`](../../tests/test_compaction_unblind.py)）

---

## 1. 长对话掉智商的三段曲线（不是压缩那一刻才变笨）

<p align="center">
  <img src="assets/compaction-lifecycle-curve.svg" alt="AI 长会话有效对齐度曲线：裸跑死扛 vs 两段式洁净室接力" width="100%" />
</p>

1. **爬坡期（约 0–150K tokens）**：核心背景和工具到位，废稿极少，信噪比最高。
2. **Context Rot 变钝期（约 200K–480K tokens）**：尚未触顶压缩，但大量试错日志、废弃代码与旧草图持续稀释注意力预算（*Lost in the Middle* / *Context Poisoning*）。
3. **Compaction 断崖 + 复印机效应（512K 斩腰）**：首次压缩丢失细粒度参数与否定约束；二次以上递归压缩触发 **Photocopy Effect** 与 **State Distortion**（把“未验证猜想”压成“已拍板定案”）。

---

## 2. 512K “斩腰” X 光尸检：四个硬数据真相

拆解 `session-003a`（26 小时、86 轮对话、4 次 Compaction）与 `session-003b`（62 轮、2 次 Compaction）压缩前后现场：

<p align="center">
  <img src="assets/compaction-photocopy-autopsy.svg" alt="512K Compaction X 光尸检：原生摘要挤兑与四类资产幸存率" width="100%" />
</p>

1. **物理信息蒸发 98% 以上，感官模态直接归零**：每次触顶把 `468K–512K` tokens 压入 `6.4K–9.3K` tokens（**50×–79× 压缩，留存率 1.3%–2.0%**）；图片、视频帧、音频波形留存率精确为 **`0.0%`**，在 `session-003a` 里连媒体文件名在 CK1 后也只留存 `4%–24%`。
2. **原生 `# User Requests` 挤兑悖论**：AGY 将用户原话保留了 `94%–100%`（`80/85`、`48/48`），让人误以为“它全记得”；但原生 `CHECKPOINT` 总上限锁在约 `28K–32K` 字符，第 4 次压缩时用户原话占比从 `19.8%` 胀到 `45.0%`（`13,000` 字符），把 LLM 技术摘要空间从 `21.9K` 挤扁到 `15.6K`（**-29%**）。
3. **工程实体半衰期 ≈ 1 次压缩，重读税飙升**：
   - 修改过的脚本/代码文件名：`session-003a` 沿 `100% → 39% → 25% → 14% → 7%` 衰减，`session-003b` 到 CK2 跌至 **`3%`**；
   - 只读加载的 `SKILL.md`：6 次真实压缩里 **3 次（50%）直接丢掉整个 `Skills & Memory Read` 小节**；
   - 压缩后前 10 轮 `read_file` 重读旧文件比例：`session-003a` 从 `8% → 67%`，`session-003b` 从 `33% → 75%`。
4. **自动压缩的「1 轮盲飞陷阱」**：在 **6/6** 次自动压缩（5 次 sample-video-app + DreamWiki `session-003d`）中，AGY 触发 `CHECKPOINT` 后会直接先跑第 1 轮模型回复，直到下一次 `PreInvocation` 才注入恢复 Hook：
   - A/B 因果现场：`session-003a` CK1 盲飞第 1 轮（step 486）立刻退化回 `python.exe -c "..."` 触发 PS 5.1 `SyntaxError`；step 494 `env-probe` 落地后，step 497 思考链秒切 Here-String 一次跑通；
   - 唯一一次手动 `/compact`（`session-003a` CK3）因紧贴新一轮用户输入触发 `PreInvocation`，**盲飞轮数为 `0`**。

---

## 3. 干预设计（[`modules/compaction-unblind/compaction_unblind.py`](../../modules/compaction-unblind/compaction_unblind.py)）

- **快路径 + 精简日志优先**：优先读同目录 `transcript.jsonl`（稳态 I/O 降 ~40%），`< 1 ms` 原始字节快判 `b'"CHECKPOINT"' not in raw`，显式跳过 `# Browser Session Checkpoint`，每压缩周期严格只注 1 次。
- **零语义猜谜的按周期拓扑恢复**：纯内存扫描（零网络/SMB `stat`），过滤一次性 `browser_evidence` 截图，按当前 Epoch 统计被驱逐媒体模态计数与目录槽位（上限 6 目录），同时自动兜底近期编辑文件（上限 5）与只读锚点（`SKILL.md`、`AGENTS.md`、`PROJECT.md`、`plan.md`、`pipeline_state.json`，上限 5），并给出精简 `transcript.jsonl` 路径用于 `rg -n` 精确回捞（`session-003a` step 1972 借此在第 4 次压缩后 10 秒捞回 1,350 步前的接口定义）。
- **440K 零 Token 跑道预警**：主会话最新 `PLANNER_RESPONSE` 越过 `440K`（~86% 顶棚）时，通过 `metadata.user_markdown`（`systemMessage: ""`、**0 模型 Token、0 KV Cache 损耗**）弹 1 行提醒，提示在大阶段前主动 `/compact` 规避 1 轮盲飞。

---

## 4. 实战收口：三秒分诊台与两段式洁净室接力

<p align="center">
  <img src="assets/compaction-triage-and-relay.svg" alt="三秒分诊台与两段式洁净室接力跑法" width="100%" />
</p>

### 三秒分诊台（翻车时迅速定位归因）
- **重新喂回原文件/图/音频立刻恢复聪明** → **Compaction 压缩失忆**（重读锚点 / `rg -n` 捞日志）。
- **尚未压缩，但新开干净小窗立刻丝滑** → **Context Rot 满窗变钝**（立刻离开脏窗口）。
- **0 压缩 + 干净窗口 + 信息齐全仍做不出来** → **Model Ceiling**（停止折腾 Hook/Memory，换工具或给高质量参考样本）。

### 两段式洁净室接力
- **Session 1（发散排雷期，上限 1–2 次压缩）**：借 440K 预警主动 `/compact`，结束前把结论人工收口为高信噪比硬盘资产（`ssot/`、`PROJECT.md`、`plan.md`、`SKILL.md`），原地丢弃废稿。
- **Session 2（洁净室交付期，0 废稿）**：新开窗口借助 Hooks + 项目外置硬盘 + 长期记忆把首轮起跑线拉到 ~83%（多模态任务开场补喂 2–3 个最小感官锚点 ~15K tokens）。实证案例：`session-003c`（0 压缩、6 轮）直接秒杀历经多次压缩的 `session-003b` v1–v4。

> **待补齐数据**：后续可把 `session-003a` / `session-003b` / `session-003c` 的原始统计指标沉淀为 `topics/003-compaction-unblind/data/` JSON 快照。
