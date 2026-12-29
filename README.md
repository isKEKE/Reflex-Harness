<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/hero-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="assets/hero-light.svg" />
  <img alt="Reflex-Harness — Empirical Coding-Agent Harness Tuning Lab for Power Users" src="assets/hero-dark.svg" width="100%" />
</picture>

<br />

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-dc2626?style=flat-square&labelColor=0f172a)](LICENSE)
[![Python 3.10+ Stdlib](https://img.shields.io/badge/Python-3.10%2B%20Stdlib%20Only-38bdf8?style=flat-square&labelColor=0f172a)](modules/env-probe/session_env_probe.py)
[![Env Errors: 174 → 0](https://img.shields.io/badge/Env%20Errors-174%20%E2%86%92%200-10b981?style=flat-square&labelColor=0f172a)](topics/001-env-probe/REPORT.md)
[![rg Adoption: 0% → 100%](https://img.shields.io/badge/rg%20Adoption-0%25%20%E2%86%92%20100%25-22d3ee?style=flat-square&labelColor=0f172a)](topics/001-env-probe/REPORT.md)
[![Harnesses: AGY · Codex · Claude Code](https://img.shields.io/badge/Harnesses-AGY%20%C2%B7%20Codex%20%C2%B7%20Claude%20Code-818cf8?style=flat-square&labelColor=0f172a)](#supported-harnesses)

<br />

**English** · [简体中文](README.zh-CN.md)

[Topics](#topics--modules) · [Why Reflex-Harness](#why-reflex-harness) · [Core Principles](#core-principles) · [Tuning Loop](#the-4-stage-tuning-loop) · [Verified Telemetry](#verified-telemetry) · [Quickstart](#quickstart) · [Harnesses](#supported-harnesses)

</div>

---

## Why Reflex-Harness?

Commercial coding-agent harnesses (**Antigravity**, **Claude Code**, **Codex**, **Pi**) ship conservative defaults built for the **lowest common denominator**: they cannot assume `rg`, `jq`, `uv`, or Git Bash exist on every user's laptop, so their system prompts push models toward slow, verbose, error-prone fallbacks.

Power users get squeezed from both sides:

- **The Lowest-Common-Denominator Tax:** You already have fast CLIs and clean local tooling installed, yet your agent burns extra turns, blows up context windows on raw logs, and hits shell quoting failures because the default prompt tells it to play it safe.
- **The New-Inertia Trap:** Copy-pasting an 800-line `AGENTS.md` or bolting on heavy third-party MCP wrappers trades old inertia for **fossilized new dogma**—adding baseline token tax and forcing extra tool steps long after models or tools evolve.

<table>
<tr>
<th width="50%">Default Harness — Lowest-Common-Denominator Inertia</th>
<th width="50%">With Reflex-Harness — Live Capability Unblinding</th>
</tr>
<tr>
<td>
<sub>224 real AGY sessions on Windows 11 before tuning:</sub><br /><br />
<code>rg</code> was used <strong>0 times</strong> (vs. 710 slow PowerShell searches), <strong>174 commands</strong> failed on PS 5.1 quoting &amp; MSYS2 Python PATH shadowing, and a single debug turn swallowed <strong>108.7K tokens</strong> of raw <code>.log</code> files.
</td>
<td>
<sub>Same machine, zero rigid rules, ~246-token <code>SessionStart</code> probe:</sub><br /><br />
Across an 8-agent SDD implementation run (86 commands), env/quoting/PATH failures dropped to <strong>0</strong>, text search flipped to <strong>100% <code>rg</code></strong> organically, and prefix cache hit rate held at <strong>89.4%</strong>.
</td>
</tr>
</table>

| Approach | Static Prompt Packs (`AGENTS.md`) | Heavy MCP Sandboxes | **Reflex-Harness** |
| :--- | :---: | :---: | :---: |
| Adapts automatically when local tools change | No (Fossilizes) | Partial | **Yes (Live FS Probe)** |
| Avoids creating rigid behavioral inertia | No | No | **Yes (Facts, Not Mandates)** |
| Zero persistent MCP schema token tax | Yes | No | **Yes (~246 tok, Cached)** |
| Proves ROI on your own real transcripts | No | Rarely | **Yes (`--compare` Regression)** |
| Preserves KV Prefix Cache across turns | Yes | Often breaks | **Yes (Zero Retroactive Edits)** |

> [!IMPORTANT]
> **Design Principle:** Treat coding-agent harness optimization like Linux kernel `sysctl` tuning—**measure your own transcripts first, inject live environment facts instead of static dogma, add hard circuit breakers only after data proves a ceiling, and revert anything that regresses step count or cache hit rate.**

---

## Core Principles

<table>
<tr>
<td width="50%" valign="top">

**1. Telemetry-First Diagnosis**  
Never guess what wastes tokens. Mine your own local `transcript.jsonl` logs to quantify exact failure causes, log swallows, CLI inertia, and P90 context peaks before changing a single line.  
→ [Topic 001 · Final Analysis Report](topics/001-env-probe/REPORT.md)

</td>
<td width="50%" valign="top">

**2. Live `SessionStart` Unblinding**  
A zero-dependency stdlib Python probe scans your live `PATH`, Python shadowing hazards, Git Bash userland, and workspace `.venv` in milliseconds—unlocking model judgment without hardcoding rules.  
→ [`modules/env-probe/`](modules/env-probe/)

</td>
</tr>
<tr>
<td width="50%" valign="top">

**3. Data-Gated Physical Fuses Only**  
Hard `PreToolUse` / `PostToolUse` hooks are added only after real logs prove probes hit a ceiling—guarding catastrophic bounds (e.g. `>20KB` raw `.log` swallows or banned/unrouted subagent calls) while leaving normal code reads 100% untouched.  
→ [`modules/read-fuse/`](modules/read-fuse/) · [`modules/subagent-scalpel/`](modules/subagent-scalpel/)

</td>
<td width="50%" valign="top">

**4. Anti-Inertia Regression Proof**  
Every change freezes a pre-change baseline JSON inside its topic folder and runs a full Before/After `--compare` check—explicitly tracking `tools/user-turn` and prefix cache rate so no optimization silently becomes overhead.  
→ [`auditors/audit_agy.py`](auditors/audit_agy.py) · [`auditors/audit_subagents.py`](auditors/audit_subagents.py)

</td>
</tr>
</table>

---

## The 4-Stage Tuning Loop

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/loop-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="assets/loop-light.svg" />
  <img alt="Reflex-Harness Evidence-First 4-Stage Tuning Loop" src="assets/loop-dark.svg" width="100%" />
</picture>
</div>

| Stage | Purpose | Location |
| :--- | :--- | :--- |
| **01 · Diagnose** | Mine local transcripts to surface real bottlenecks and freeze a baseline | [`auditors/`](auditors/) · [`topics/<NNN>/data/`](topics/README.md) |
| **02 · Unblind** | Inject compact live capability / compaction / routing facts at hook boundaries | [`modules/env-probe/`](modules/env-probe/) · [`modules/compaction-unblind/`](modules/compaction-unblind/) |
| **03 · Fuse** | Add physical bounds *only* where post-probe data proves a persistent ceiling | [`modules/read-fuse/`](modules/read-fuse/) · [`modules/subagent-scalpel/`](modules/subagent-scalpel/) |
| **04 · Verify** | Audit real workloads (`--compare` / `--session`) and archive one self-contained topic dossier | [`topics/`](topics/README.md) · [`tests/`](tests/) |

---

## Verified Telemetry

All metrics below are measured directly from real local Antigravity (`v2.41.1` / `gemini-4-neon-xhigh`) transcripts on Windows—no synthetic benchmarks.

| Metric | Pre-Tuning Baseline (`224` Sessions) | 14-Day Cohort (`437` Sessions · `--compare`) | Takeaway |
| :--- | :---: | :---: | :--- |
| **Anti-Inertia (`tools / user-turn`)** | `18.10` | **`15.00`** (`-17.1%`) | Zero new-inertia tax across 23,624 tool calls |
| **Command Failure Rate** | `12.0%` (`463 / 3,865`) | **`8.3%`** (`412 / 4,968`, `-3.7 pp`) | PS 5.1 quoting rate `-61%`; PySSL `8 → 0` |
| **Text Search: `rg` vs `Select-String`** | `0` vs `198` (`0.0%`) | **`320` vs `76` (`80.8%`)** (`fd`: `0 → 24`) | Organic switch with zero forced prompt rules |
| **Context Peak P90 / `>= 300K` Rate** | `342.6K` / `15.2%` | **`303.4K` (`-11.4%`) / `10.3%` (`-4.9 pp`)** | Paired with `read-fuse` (`98.58%` pass-through, `-96.1%` on `114` hits) |
| **Subagent `default/inherit` (Topic 004)** | `86.4%` (`70 / 81` work) | **`0.0%`** (`0 / 42` work · `121` sessions) | `Helium` MoE `0 → 17`; `>= 6K` replies `21 → 2` |

> Read the full cohorts in **[Topic 001](topics/001-env-probe/REPORT.md)** ([中文](topics/001-env-probe/REPORT.zh-CN.md)), **[Topic 002](topics/002-read-fuse/REPORT.md)** ([中文](topics/002-read-fuse/REPORT.zh-CN.md)), and **[Topic 004](topics/004-subagent-scalpel/REPORT.md)** ([中文](topics/004-subagent-scalpel/REPORT.zh-CN.md)).

---

## Quickstart

Zero external dependencies—only Python 3.10+ stdlib.

### 1. Freeze Your Pre-Tuning Baseline
```powershell
git clone https://github.com/isKEKE/Reflex-Harness.git
cd Reflex-Harness
python .\auditors\audit_agy.py --save-baseline .\baseline_snapshot.json
```

### 2. Wire Modules into Your Harness (AGY)
Copy the module folders you want from `modules/<name>/` (or point directly at them) and merge [`adapters/agy/hooks.example.json`](adapters/agy/hooks.example.json) into `~/.gemini/config/hooks.json`. Dry-run any module anytime via stdin:

```powershell
'{"hookEventName":"SessionStart","cwd":"."}' | python .\modules\env-probe\session_env_probe.py --harness agy
```

### 3. Run Real Work, Then Audit Before vs. After
```powershell
# Compare all post-change sessions against your frozen baseline
python .\auditors\audit_agy.py --compare .\topics\001-env-probe\data\baseline_2026-12-15.json

# Deep-dive a single conversation and all its spawned subagents
python .\auditors\audit_agy.py --session <conversation-uuid>
```

---

## Supported Harnesses

| Harness | Modules (`modules/`) | Transcript Auditors (`auditors/`) | Status |
| :--- | :--- | :--- | :--- |
| **Antigravity (AGY)** | `--harness agy` (`SessionStart` / `PreInvocation` / `PreToolUse` / `PostToolUse`) | [`audit_agy.py`](auditors/audit_agy.py) · [`audit_read_fuse.py`](auditors/audit_read_fuse.py) · [`audit_subagents.py`](auditors/audit_subagents.py) | Production-verified |
| **Codex CLI** | `--harness codex` (`env-probe`, `subagent-scalpel`) | Planned | Probe format ready *(unverified in production)* |
| **Claude Code** | `--harness claude-code` (`env-probe`, `subagent-scalpel`) | Planned | Probe format ready *(unverified in production)* |

<details>
<summary><strong>Inspect what <code>env-probe</code> injects (~246 tokens, pure filesystem scan)</strong></summary>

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

Every line is dynamically discovered—install `fd` or `ruff` tomorrow and it appears automatically; fix your `PATH` ordering and the shadowing note vanishes on its own.

</details>

---

## Topics & Modules

Every optimization topic is archived in one self-contained folder under [`topics/<NNN-slug>/`](topics/README.md) (report + `notes/` + `data/` + `assets/`), paired 1:1 with a composable runtime module under `modules/<name>/`. Companion open-source projects: [`Gantry-SDD`](https://github.com/isKEKE/Gantry-SDD) and [`DreamWiki`](https://github.com/isKEKE/DreamWiki).

| Topic | Module | Scope | Status | Reports & Backing Evidence |
| :---: | :--- | :--- | :---: | :--- |
| **001** | [`env-probe`](modules/env-probe/) | **SessionStart Capability Unblinding** — 224→437 session 14-day `--compare` proof, WindowsApps 0-byte alias filter & L0/L1 non-PATH discovery | `Validated` | [EN](topics/001-env-probe/REPORT.md) · [中文](topics/001-env-probe/REPORT.zh-CN.md) · [`data/`](topics/001-env-probe/data/) |
| **002** | [`read-fuse`](modules/read-fuse/) | **Tiered Physical Read Fuse** — 425-session cohort (`98.58%` pass-through, `114` triggers, `-96.1%` payload compression, `-31.5%` 46KB truncation rate) | `Validated` | [EN](topics/002-read-fuse/REPORT.md) · [中文](topics/002-read-fuse/REPORT.zh-CN.md) · [`data/`](topics/002-read-fuse/data/) |
| **003** | [`compaction-unblind`](modules/compaction-unblind/) | **Post-Compaction Unblinding & Runway Nudge** — 11-session 512K compaction autopsy, epoch-scoped recovery after `CHECKPOINT` & 0-token `440K` `/compact` nudge | `Validated · Active` | [512K 尸检与防失忆报告 (中文)](topics/003-compaction-unblind/REPORT.zh-CN.md) · [Module README](modules/compaction-unblind/README.md) |
| **004** | [`subagent-scalpel`](modules/subagent-scalpel/) | **Subagent Scalpel** — 538→121 session `--compare` (`default/inherit 86.4%→0.0%`, `Helium 0→17`), `PreToolUse` gate, blackbox receipts & structured-record leak fix | `Routing Validated · Re-Audit Pending` | [EN](topics/004-subagent-scalpel/REPORT.md) · [中文](topics/004-subagent-scalpel/REPORT.zh-CN.md) · [`data/`](topics/004-subagent-scalpel/data/) |

> **Maturity note:** Topics marked `Validated` have completed empirical before/after cohort verification; topics marked `Routing Validated · Re-Audit Pending` have validated primary routing gains while a surfaced isolation fix awaits post-deploy re-audit.  
> Repository map for contributors/agents: [`AGENTS.md`](AGENTS.md) · Topic template: [`topics/TEMPLATE.md`](topics/TEMPLATE.md).
