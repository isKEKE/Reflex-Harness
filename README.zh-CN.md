<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/hero-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="assets/hero-light.svg" />
  <img alt="Reflex-Harness — 面向深度玩家的 Coding-Agent Harness 实证性能调优实验室" src="assets/hero-dark.svg" width="100%" />
</picture>

<br />

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-dc2626?style=flat-square&labelColor=0f172a)](LICENSE)
[![Python 3.10+ Stdlib](https://img.shields.io/badge/Python-3.10%2B%20Stdlib%20Only-38bdf8?style=flat-square&labelColor=0f172a)](modules/env-probe/session_env_probe.py)
[![Env Errors: 174 → 0](https://img.shields.io/badge/Env%20Errors-174%20%E2%86%92%200-10b981?style=flat-square&labelColor=0f172a)](topics/001-env-probe/REPORT.zh-CN.md)
[![rg Adoption: 0% → 100%](https://img.shields.io/badge/rg%20Adoption-0%25%20%E2%86%92%20100%25-22d3ee?style=flat-square&labelColor=0f172a)](topics/001-env-probe/REPORT.zh-CN.md)
[![Harnesses: AGY · Codex · Claude Code](https://img.shields.io/badge/Harnesses-AGY%20%C2%B7%20Codex%20%C2%B7%20Claude%20Code-818cf8?style=flat-square&labelColor=0f172a)](#支持矩阵)

<br />

[English](README.md) · **简体中文**

[专题与模块](#专题与模块总览) · [为什么做](#为什么做-reflex-harness) · [核心原则](#核心原则) · [四步调优闭环](#四步实证调优闭环) · [实测遥测](#实测遥测) · [快速上手](#快速上手) · [支持矩阵](#支持矩阵)

</div>

---

## 为什么做 Reflex-Harness？

商业 Coding-Agent Harness（**Antigravity**、**Claude Code**、**Codex**、**Pi**）为了保证普通用户开箱零报错，默认只能按**最低公分母**编写提示词：它们不敢假设每台机器都装了 `rg`、`jq`、`uv` 或 Git Bash，只能把模型推向最通用、最慢、最容易撞上限的兜底路径。

深度玩家因此两头挨打：

- **最低公分母税（Lowest-Common-Denominator Tax）**：你本机明明装满高速工具链，Agent 却依然在默认惯性下多烧轮次、生吞整本原始日志、反复在 Shell 引号和 PATH 冲突上摔跤，账单全由你自己买单。
- **新惯性陷阱（New-Inertia Trap）**：盲目照抄网上 800 行 `AGENTS.md` 或硬挂十几个重型 MCP，本质只是用**另一套僵化的新教条**替换旧惯性——不仅常驻吃掉基础上下文，还会在模型或工具演进后变成负优化。

<table>
<tr>
<th width="50%">默认 Harness — 最低公分母惯性</th>
<th width="50%">接入 Reflex-Harness — 动态能力摘眼罩</th>
</tr>
<tr>
<td>
<sub>调优前本机 Windows 11 上 224 份真实 AGY 会话：</sub><br /><br />
<code>rg</code> 实际只用了 <strong>0 次</strong>（对应 710 次慢速 PowerShell 检索），<strong>174 条命令</strong> 死于 PS 5.1 引号撕裂与 MSYS2 Python 遮蔽，单轮排障生吞 <strong>108.7K tokens</strong> 原始 <code>.log</code>。
</td>
<td>
<sub>同一台机器、零强制规则、仅 ~246 tokens <code>SessionStart</code> 探针：</sub><br /><br />
在 8 代理完整 SDD 实战（86 条命令）中，环境/引号/PATH 报错归零至 <strong>0 次</strong>，文本检索自然 <strong>100% 切到 <code>rg</code></strong>，前缀缓存命中率稳在 <strong>89.4%</strong>。
</td>
</tr>
</table>

| 方案对比 | 静态规则包（`AGENTS.md`） | 重型 MCP 沙箱代理 | **Reflex-Harness** |
| :--- | :---: | :---: | :---: |
| 本机工具链变动时自动同步 | 否（迅速化石化） | 部分 | **是（实时文件系统探测）** |
| 不制造新的死板行为惯性 | 否 | 否 | **是（只喂事实，不写教条）** |
| 零常驻 MCP Schema Token 税 | 是 | 否 | **是（~246 tok，全程缓存）** |
| 用你自己的真实日志证明 ROI | 否 | 极少 | **是（`--compare` 前后回归）** |
| 完整保留多轮 KV Prefix Cache | 是 | 经常打断 | **是（零事后篡改历史）** |

> [!IMPORTANT]
> **核心理念**：像调优 Linux 内核 `sysctl` 一样克制地调优 Agent Harness——**先审计真实 transcript 找瓶颈，用活事实摘掉眼罩而非写死规则，只在数据证明探针到顶处加物理保险丝，凡导致步数上升或缓存下降的改动一律回滚。**

---

## 核心原则

<table>
<tr>
<td width="50%" valign="top">

**1. 遥测先行（Telemetry-First）**  
绝不拍脑袋猜谁在烧 Token。先用只读审计脚本挖透本地 `transcript.jsonl`，把真实报错归因、日志吞噬、CLI 惯性和 P90 上下文峰值量化出来再动手。  
→ [Topic 001 · 终版分析报告](topics/001-env-probe/REPORT.zh-CN.md)

</td>
<td width="50%" valign="top">

**2. 动态 `SessionStart` 摘眼罩**  
零依赖纯标准库 Python 探针在启动时扫描本机 `PATH`、Python 遮蔽地雷、Git Bash 工具集与工作区 `.venv`——只向模型陈述活事实，把临场判断还给强模型。  
→ [`modules/env-probe/`](modules/env-probe/)

</td>
</tr>
<tr>
<td width="50%" valign="top">

**3. 只设数据驱动的物理熔断，绝不微操判断**  
只在真实日志证明探针触顶的极端场景加硬护栏（如 `>20KB` 原始 `.log` 爆读、禁模或无路由子代理并发），普通源码阅读与正常开发判断 100% 直通。  
→ [`modules/read-fuse/`](modules/read-fuse/) · [`modules/subagent-scalpel/`](modules/subagent-scalpel/)

</td>
<td width="50%" valign="top">

**4. 反新惯性回归验毒**  
每次调优前在对应专题下冻结基线快照 JSON，跑完真实任务后运行 `--compare` 核验前后变化——重点盯防 `tools/user-turn` 步数膨胀与缓存命中率回落。  
→ [`auditors/audit_agy.py`](auditors/audit_agy.py) · [`auditors/audit_subagents.py`](auditors/audit_subagents.py)

</td>
</tr>
</table>

---

## 四步实证调优闭环

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/loop-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="assets/loop-light.svg" />
  <img alt="Reflex-Harness 四步实证调优闭环" src="assets/loop-dark.svg" width="100%" />
</picture>
</div>

| 阶段 | 核心动作 | 对应目录 |
| :--- | :--- | :--- |
| **01 · Diagnose** | 扫描本地历史日志，锁定真实瓶颈并冻结基线 | [`auditors/`](auditors/) · [`topics/<NNN>/data/`](topics/README.md) |
| **02 · Unblind** | 在关键节点注入极薄本机能力 / 压缩防失忆 / 路由事实 | [`modules/env-probe/`](modules/env-probe/) · [`modules/compaction-unblind/`](modules/compaction-unblind/) |
| **03 · Fuse** | 仅在数据证明探针触顶的极端场景加物理安全阀 | [`modules/read-fuse/`](modules/read-fuse/) · [`modules/subagent-scalpel/`](modules/subagent-scalpel/) |
| **04 · Verify** | 实跑后用 `--compare` / `--session` 验毒，按专题一站归档 | [`topics/`](topics/README.md) · [`tests/`](tests/) |

---

## 实测遥测

以下全部数据直接采自 Windows 11 本机真实 Antigravity（`v2.41.1` / `gemini-4-neon-xhigh`）会话日志，非合成榜单。

| 指标 | 探针前基线（224 会话） | Topic 001 首战验证（`session-001b` · 8 代理） | 结论 |
| :--- | :---: | :---: | :--- |
| **PS 5.1 引号 / 解析报错** | `140` 次 | **`0 / 86`** | 仅凭事实提示自然采用 Here-String `10×`，报错清零 |
| **MSYS2 Python 缺包 / SSL 报错** | `34` 次（`26 + 8`） | **`0 / 86`** | 自然切换 `uv`（`50×`）与完整 Python（`4×`） |
| **文本检索：`rg` vs `Select-String`** | `0` vs `198`（**`0.0%`**） | `10` vs `0`（**`100.0%`**） | 零强制规则下 100% 自发切换 |
| **46KB 截断 / Compact 次数** | `57` / `37` | **`0` / `0`** | 196 轮平均前缀缓存命中率 **`89.4%`** |
| **暴露的下一层上限（后续靶点）** | 切片率 `25.2%` | 切片率 `15.7%`（`210` 次 / `2.8 MB`） | 直接催生 Topic 002（`read-fuse`）与 Topic 004（`subagent-scalpel`） |

> 直接看完整归因与否决清单：**[Topic 001 终版分析报告（`topics/001-env-probe/REPORT.zh-CN.md`）](topics/001-env-probe/REPORT.zh-CN.md)**（[English](topics/001-env-probe/REPORT.md)）。

---

## 快速上手

零第三方依赖，仅需 Python 3.10+ 标准库。

### 1. 冻结调优前基线
```powershell
git clone https://github.com/isKEKE/Reflex-Harness.git
cd Reflex-Harness
python .\auditors\audit_agy.py --save-baseline .\baseline_snapshot.json
```

### 2. 按需接入模块（AGY）
从 `modules/<name>/` 拷贝所需模块（或直接指向本仓路径），参考 [`adapters/agy/hooks.example.json`](adapters/agy/hooks.example.json) 合并进 `~/.gemini/config/hooks.json`，随时可本地干跑验证：

```powershell
'{"hookEventName":"SessionStart","cwd":"."}' | python .\modules\env-probe\session_env_probe.py --harness agy
```

### 3. 跑真实任务后做 Before / After 验毒
```powershell
# 对比上线前后的全量指标（含 tools/user-turn 防新惯性检验）
python .\auditors\audit_agy.py --compare .\topics\001-env-probe\data\baseline_2026-12-15.json

# 深度解剖单个会话及其派生的全部子代理
python .\auditors\audit_agy.py --session <conversation-uuid>
```

---

## 支持矩阵

| Harness | 调优模块（`modules/`） | 日志审计（`auditors/`） | 状态 |
| :--- | :--- | :--- | :--- |
| **Antigravity (AGY)** | `--harness agy`（`SessionStart` / `PreInvocation` / `PreToolUse` / `PostToolUse`） | [`audit_agy.py`](auditors/audit_agy.py) · [`audit_subagents.py`](auditors/audit_subagents.py) | 实战验证 |
| **Codex CLI** | `--harness codex`（`env-probe`、`subagent-scalpel`） | 规划中 | 探针格式就绪 *（尚未实战验证）* |
| **Claude Code** | `--harness claude-code`（`env-probe`、`subagent-scalpel`） | 规划中 | 探针格式就绪 *（尚未实战验证）* |

<details>
<summary><strong>查看 <code>env-probe</code> 实际注入内容（约 246 tokens，纯文件系统扫描）</strong></summary>

<br />

```text
<local_env_capabilities>
Live SessionStart toolchain probe (factual local capabilities — not rigid rules; pick whatever is fastest and cleanest for the task):
- Native CLIs verified on PATH (usable directly in run_command):
  - search/nav: rg
  - data/media: jq, sqlite3, ffmpeg, ffprobe
  - dev/runtime: uv, pytest, git, node, bun, cargo
- Shell note (Windows PowerShell 5.1, UTF-8): native CLIs above (e.g. `rg`, `jq`) work directly without switching shells; for multi-line Python snippets, single-quoted here-string (`@' ... '@ | python -`) avoids PS 5.1 quote-stripping issues seen with `python -c "..."`.
- Python: bare `python` resolves to MSYS2 (...); fuller Python is at ... (or `uv`)
- Unix shell: bare `bash` resolves to WSL; Git Bash is at ... (Unix utils `awk, sed, head, tail, wc, grep, xargs` in ...)
</local_env_capabilities>
```

每一行均为实时探测：明天装了 `fd` 或 `ruff` 会自动出现；改顺了系统 `PATH` 后遮蔽提醒会自动消失，绝不化石化。

</details>

---

## 专题与模块总览

所有调优专题统一以**一专题一盒**的方式归档在 [`topics/<NNN-slug>/`](topics/README.md)（终版报告 + `notes/` 过程记录 + `data/` 基线快照 + `assets/` 配图），与 `modules/<name>/` 下的独立运行时模块 1:1 对应；配套开源项目：[`Gantry-SDD`](https://github.com/isKEKE/Gantry-SDD) 与 [`DreamWiki`](https://github.com/isKEKE/DreamWiki)。

| 专题编号 | 对应模块 | 优化范围 | 状态 | 报告与依据 |
| :---: | :--- | :--- | :---: | :--- |
| **001** | [`env-probe`](modules/env-probe/) | **SessionStart 动态能力摘眼罩** — 247K 日志黑洞诊断、224 会话基线、零强制探针与 8 代理 SDD 实测 | `已验证 · 持续观测` | [English](topics/001-env-probe/REPORT.md) · [简体中文](topics/001-env-probe/REPORT.zh-CN.md) · [`notes/`](topics/001-env-probe/notes/) |
| **002** | [`read-fuse`](modules/read-fuse/) | **分层物理读文件熔断** — `>20KB` 日志自动结构化摘要、巨型源码 AST 骨架预览，普通源码 100% 直通 | `已部署 · 待补遥测` | [专题卡片](topics/002-read-fuse/README.md) · [模块说明](modules/read-fuse/README.md) |
| **003** | [`compaction-unblind`](modules/compaction-unblind/) | **512K 压缩尸检与防失忆恢复** — 11 场长会话实证、按周期恢复文件/媒体/Skill 坐标与 0 Token `440K` `/compact` 提醒 | `已验证 · 实战中` | [512K 尸检与防失忆报告](topics/003-compaction-unblind/REPORT.zh-CN.md) · [模块说明](modules/compaction-unblind/README.md) |
| **004** | [`subagent-scalpel`](modules/subagent-scalpel/) | **Subagent Scalpel 动态路由、物理门禁与黑匣子底单** — 538 会话基线、`model_policy.json`（`T0–T3` + 禁模黑名单）、`PreToolUse` 护栏与零 Token 测谎索引 | `实验阶段 · 刚部署` | [设计方案与复查手册](topics/004-subagent-scalpel/REPORT.zh-CN.md) · [英文基线记录](topics/004-subagent-scalpel/notes/baseline.md) |

> **成熟度说明**：标为「已验证」的专题已完成真实前后数据闭环；标为「待补遥测」或「实验阶段 · 刚部署」的专题先公开设计思路、可运行代码与冻结基线，尚未完成完整周期的实战归因验证。  
> 仓库目录地图见 [`AGENTS.md`](AGENTS.md) · 新专题模板见 [`topics/TEMPLATE.md`](topics/TEMPLATE.md)。
