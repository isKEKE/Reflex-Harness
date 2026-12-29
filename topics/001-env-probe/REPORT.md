# Topic 001: SessionStart Capability Unblinding — Final Analysis Report

**English** · [简体中文](REPORT.zh-CN.md) · [All Reports](../README.md) · [README](../../README.md)

> **Topic Scope**: Diagnosing default harness inefficiency on Windows (`Antigravity App v2.41.1` / `gemini-4-neon-xhigh`), eliminating the lowest-common-denominator tax via a zero-rule `SessionStart` dynamic environment probe, and verifying sustained gains across a 14-day, 437-session production cohort.
>
> **Backing Evidence**: [Log-Bloat Autopsy](notes/log-bloat-autopsy.md) · [Day-1 Validation](notes/session-start-env-probe.md) · [`data/baseline_2026-12-15.json`](data/baseline_2026-12-15.json) · [`data/compare_2026-12-29.json`](data/compare_2026-12-29.json)
>
> **Status**: `Validated` (14-day 437-session `--compare` cohort regression complete on `2026-12-29`; zero anti-inertia regression)

---

## 1. Executive Scorecard

| Dimension | Pre-Tuning Baseline (`224` Sessions) | Day-1 Validation (`session-001b` · 8 Agents) | 14-Day Cohort `--compare` (`437` Sessions) | Verdict |
| :--- | :---: | :---: | :---: | :--- |
| **Probe Coverage** | `0 / 224` (`0.0%`) | `8 / 8` (`100.0%`) | **`437 / 437` (`100.0%`)** | Full coverage + compaction recovery |
| **Anti-Inertia (`tools / user-turn`)** | `18.10` | — | **`15.00`** (`-17.1%`) | Zero new inertia; fewer steps per turn |
| **Command Failure Rate** | `12.0%` (`463 / 3,865`) | — | **`8.3%`** (`412 / 4,968`, `-3.7 pp`) | Sustained failure drop across workloads |
| **PS 5.1 Quoting / Syntax Errors** | `140` (`3.62%` / cmd) | `0 / 86` | **`70`** (`1.41%` / cmd, `-61.1%` rate) | `here-string` adopted **`839×`** organically |
| **MSYS2 Python Pkg / SSL Shadowing** | `26` pkg + `8` SSL | `0 / 86` | **`7` pkg + `0` SSL** (`uv` **`154×`**) | SSL failures eliminated; pkg rate `-79%` |
| **Fast CLI (`rg`) vs. `Select-String`** | `0` vs. `198` (`0.0%`) | `10` vs. `0` (`100.0%`) | **`320` vs. `76` (`80.8%`)** (`fd`: `0 → 24`) | Organic switch with zero forced mandates |
| **Context Peak P90 / `>= 300K` Rate** | `342.6K` / `15.2%` | `0` compacts (`89.4%` cache) | **`303.4K` (`-11.4%`) / `10.3%` (`-4.9 pp`)** | Lower tail bloat across 437 real sessions |

**Bottom Line**: Injecting a compact, deterministic **live local environment fact snapshot** at `SessionStart` (and after each `CHECKPOINT` compaction) cut command failure rates by **3.7 pp** (`12.0% → 8.3%`), slashed PowerShell quoting error rates by **61%**, eliminated Python SSL errors (`8 → 0`), flipped text search to **`rg` 80.8%** (`0 → 320` hits) organically, and **reduced `tools/user-turn` from `18.1` to `15.0` (`-17.1%`)**—proving zero new-inertia tax across 14 days and 437 real sessions.

---

## 2. Root-Cause Diagnosis: Why Default Harnesses Bleed Power Users

### 2.1 The Lowest-Common-Denominator Tax
Commercial harnesses must prevent crashes for average users who do not have `rg`, `fd`, `jq`, or Git Bash installed. Their default tool descriptions actively discourage modern CLI utilities (e.g., warning agents not to assume POSIX tools on Windows). Power users pay this safety margin silently in extra turns, failed PowerShell quoting, and blown context windows.

### 2.2 Harness vs. Model Attribution
Forensic inspection of `session-001a` (247.4K at Step 43; 316.4K at Step 80) and cross-model comparison across 223 local sessions separated platform gaps from model behavior (qualitatively dominated by harness affordances with model-level amplification):

- **Harness Gap (primary driver)**:
  - `read_file` grants a wide 800-line / 46,080-byte window and its truncation message explicitly coaches the model to paginate with `ByteOffset=46080`—inviting full ingestion of 155KB `.log` files.
  - Even `claude-opus-5-5-high` inside AGY dropped to **1.6%** line-range slicing (125 calls). What feels like "model restraint" in Claude Code is heavily driven by Claude Code's `Read` token cap, dedicated `GrepTool`, and hot-cache `Microcompact (cache_edits)`.
  - AGY currently runs an append-only strategy: retain all raw tool payloads behind high-hit Prompt Cache until hitting the 512K compaction wall, with no mid-flight budget signal to the model.
- **Model Amplification (secondary driver)**:
  - Gemini 4 Neon is trained around a 1M native window and a 95%-off Prompt Cache (\$0.15/1M). On Terminal-Bench 4.1, Neon's per-token price is 37.5% of GPT-6.3 Astra's (\$3/\$15 vs. \$8/\$40), yet its per-task cost is **32% higher** (\$5.82 vs. \$4.40)—reflecting weaker RL austerity on token volume.
  - Gemini's SentencePiece tokenizer splits **every digit into 1 token**, turning timestamp-heavy logs (44,986 digits in `core.log` + `llama-server.log`) into ~1.9 chars/token context bombs—nearly 1.5× denser than source code.

---

## 3. Evidence Summary (Autopsy → Day-1 → 14-Day Cohort)

1. **Autopsy & Baseline ([notes/log-bloat-autopsy.md](notes/log-bloat-autopsy.md))**:
   Debunked the "video ate my context" intuition on `session-001a`—the 231.3s 720p video took only **26.4K (10.7%)**, while raw `.log` reads consumed **108.7K (44.0%)** and 12 whole-file source reads consumed **74.4K (30.1%)**. Froze the 224-session baseline (`3,865` cmds, `12.0%` non-zero, `140` PS 5.1 quoting fails, `34` MSYS2 Python fails, `rg = 0` vs. `Select-String/Get-ChildItem = 710`, P90 peak `342.6K`, `18.1 tools/user-turn`).
2. **Day-1 Tier A Validation ([notes/session-start-env-probe.md](notes/session-start-env-probe.md))**:
   Deployed [`modules/env-probe/session_env_probe.py`](../../modules/env-probe/session_env_probe.py) (pure filesystem scan, zero hard blocks, zero static rules). Across the first 55-minute SDD run (`session-001b`, 1 coordinator + 7 workers, 196 turns): **8/8 agents** injected cleanly; **0/86** env/quoting/PATH failures; `rg` adopted **100%** over `Select-String` (`10` vs. `0`); `here-string` used **10×**; `uv`/full Python used **54×**.
3. **14-Day Cohort Regression ([`data/compare_2026-12-29.json`](data/compare_2026-12-29.json))**:
   Audited `437` post-deploy sessions (`1,575` user turns, `23,624` tool calls, `4,968` shell commands) against the `2026-12-15` baseline via `python auditors/audit_agy.py --compare topics/001-env-probe/data/baseline_2026-12-15.json`:
   - `tools/user-turn`: `18.1 → 15.0` (`-3.1` tools/turn, confirming zero inertia overhead);
   - `cmd_fail_pct`: `12.0% → 8.3%` (`-3.7 pp`); `py_ssl_errs`: `8 → 0`; `py_module_errs`: `26 → 7`; `ps_quote_errs`: `140 → 70` across `28.5%` more commands (`here_string_py = 839` vs. `py_dash_c = 109`);
   - `rg`: `0 → 320` vs. `Select-String`: `198 → 76` (`80.8%` `rg` share); `fd`: `0 → 24` (installed late in the window);
   - `ctx_p90`: `342,601 → 303,440` (`-39,161` tokens); `>= 300K` sessions: `15.2% → 10.3%` (`-4.9 pp`).
   - *Note*: `Get-ChildItem` remained high (`654`) across the early window before `fd` was installed on `2026-12-27`; post-`fd` sessions already show `24` organic `fd` calls.

---

## 4. Explicitly Rejected Alternatives (Anti-Bloat Decisions)

| Candidate | Why It Is Popular Online | Why We Rejected / Deferred It |
| :--- | :--- | :--- |
| **AGY `Orchestrator`** | Splits Planner + Executor models | Cross-model handoffs break KV Prefix Cache reuse and add coordination turns. |
| **`context-mode` MCP** | Sandboxes tool outputs into SQLite FTS5 | Overlaps with native AGY `PostToolUse.overwriteResult` + local memory; forces non-native MCP calls. |
| **Global `Serena` / `CodeGraph` MCP** | LSP / Tree-sitter code navigation | Heavy Windows multi-language LSP overhead + persistent MCP schema tax on a 32.8K baseline; `rg` + slicing covers 90% of <100K-LOC repos. |
| **Caveman Mode** | Telegraphic ultra-short replies | Saves cheap output prose (<3% of context) while harming reasoning clarity. |
| **Detour CLIs (`es.exe`, `yt-dlp`, `markitdown`, `ast-grep`, `magick`, `duckdb`, `pwsh`, `lazygit`)** | Broad power-user CLI packs | Sparse prior density, double-quoting hazards, or "hammer effect" detours; hard-excluded via `FORBIDDEN_TOOLS`. |
| **Global `RTK` Rewrite (Immediate)** | Compresses CLI stdout 60–90% | Risk of breaking complex Windows PowerShell 5.1 pipelines; defer until whitelist need is proven. |

---

## 5. Module Hardening & Follow-Up Topics

1. **`env-probe` Hardening (`session_env_probe.py`)**:
   - Implemented Windows 0-byte `WindowsApps` `AppExecutionAliases` filtering (`_is_windowsapps_zero_byte_alias` / `_which_real`), cleanly falling through to real binaries later on `PATH`.
   - Implemented **L0 Push (minimal curated non-PATH headless/CLI whitelist, capped at 6 tools) + L1 Pull (on-demand local software inventory JSON)** with explicit `FORBIDDEN_TOOLS` exclusion fence, keeping the added prompt footprint bounded (`~90` tokens on top of the `~203`-token PATH baseline).
2. **Follow-Up Topics (Validated / Deployed)**:
   - **[Topic 002 · `read-fuse`](../002-read-fuse/REPORT.md)**: `Validated` across `425` post-deploy sessions (`98.58%` pass-through, `-96.1%` size reduction on `114` intercepted reads).
   - **[Topic 004 · `subagent-scalpel`](../004-subagent-scalpel/REPORT.md)**: Cut work subagent `default/inherit` from `86.4% → 0.0%` (`42` post-deploy work calls); child-hook byte-scan leak fix verified in unit tests and queued for post-fix re-audit.
