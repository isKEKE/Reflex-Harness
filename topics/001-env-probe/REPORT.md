# Topic 001: SessionStart Capability Unblinding — Final Analysis Report

**English** · [简体中文](REPORT.zh-CN.md) · [All Reports](../README.md) · [README](../../README.md)

> **Topic Scope**: Diagnosing default harness inefficiency on Windows 11 (`Antigravity App v2.41.1` / `gemini-4-neon-xhigh`), eliminating the lowest-common-denominator tax via a zero-rule `SessionStart` dynamic environment probe, and measuring the next real ceiling across an 8-agent SDD run.
>
> **Backing Evidence (English-only)**: [Log-Bloat Autopsy](notes/log-bloat-autopsy.md) · [Env Probe Validation](notes/session-start-env-probe.md) · [`data/baseline_2026-12-15.json`](data/baseline_2026-12-15.json)
>
> **Status**: `Observing` (First multi-agent SDD validation complete; 1-week cohort review scheduled for `2026-12-25`)

---

## 1. Executive Scorecard

| Dimension | Pre-Tuning Baseline (224 Sessions) | Post-Probe Validation (`session-001b` · 8 Agents) | Verdict |
| :--- | :---: | :---: | :--- |
| **PS 5.1 Quoting / Syntax Failures** | `140` errors | **`0 / 86`** | Eliminated via live `SessionStart` fact |
| **MSYS2 Python Pkg / SSL Shadowing** | `34` errors (`26 + 8`) | **`0 / 86`** | Eliminated via live PATH disclosure |
| **Fast CLI (`rg`) vs. `Select-String`** | `0` vs. `198` (`0.0%`) | **`10` vs. `0` (`100.0%`)** | Organic 100% switch, zero prompt mandates |
| **Prefix Cache Hit Rate / Compacts** | 37 compacts | **`89.4%` · `0` compacts** | Zero cache invalidation |
| **Raw `.log` Swallowing Risk** | `108.7K` in 1 turn (`session-001a`) | **Unmitigated (Monitoring)** | Deferred to data-gated Topic 002 |
| **Multi-Agent Whole-File Re-Reads** | `25.2%` sliced | **`15.7%` sliced** (`210` reads / `2.8MB`) | Newly exposed next ceiling |
| **Uniform `xhigh` Worker Spend** | — | **~$24.2** across 1+7 `xhigh` agents | Newly exposed next ceiling |

**Bottom Line**: Injecting **~246 tokens of live, verified local environment facts** at `SessionStart` completely eliminated Windows shell/PATH/CLI friction without writing a single coercive rule. With environment noise gone, the remaining cost and context ceilings are cleanly isolated to **multi-agent effort routing**, **repeated whole-file reads**, and **unfiltered log/test dumps**.

---

## 2. Root-Cause Diagnosis: Why Default Harnesses Bleed Power Users

### 2.1 The Lowest-Common-Denominator Tax
Commercial harnesses must prevent crashes for average users who do not have `rg`, `fd`, `jq`, or Git Bash installed. Their default tool descriptions actively discourage modern CLI utilities (e.g., warning agents not to assume POSIX tools on Windows). Power users pay this safety margin silently in extra turns, failed PowerShell quoting, and blown context windows.

### 2.2 Harness (~70%) × Model (~30%) Attribution
Forensic inspection of `session-001a` (247.4K at Step 43; 316.4K at Step 80) and cross-model comparison across 223 local sessions separated platform gaps from model behavior:

- **Harness Gap (~70%)**:
  - `read_file` grants a wide 800-line / 46,080-byte window and its truncation message explicitly coaches the model to paginate with `ByteOffset=46080`—inviting full ingestion of 155KB `.log` files.
  - Even `claude-opus-5-5-high` inside AGY dropped to **1.6%** line-range slicing (125 calls). What feels like "model restraint" in Claude Code is heavily driven by Claude Code's `Read` token cap, dedicated `GrepTool`, and hot-cache `Microcompact (cache_edits)`.
  - AGY currently runs an append-only strategy: retain all raw tool payloads behind high-hit Prompt Cache until hitting the 512K compaction wall, with no mid-flight budget signal to the model.
- **Model Amplification (~30%)**:
  - Gemini 4 Neon is trained around a 1M native window and a 95%-off Prompt Cache ($0.15/1M). On Terminal-Bench 4.1, Neon's per-token price is 37.5% of GPT-6.3 Astra's ($3/$15 vs. $8/$40), yet its per-task cost is **32% higher** ($5.82 vs. $4.40)—reflecting weaker RL austerity on token volume.
  - Gemini's SentencePiece tokenizer splits **every digit into 1 token**, turning timestamp-heavy logs (44,986 digits in `core.log` + `llama-server.log`) into ~1.9 chars/token context bombs—nearly 1.5× denser than source code.

---

## 3. Evidence Summary (Experiments 001 → 002)

1. **Autopsy & Baseline ([notes/log-bloat-autopsy.md](notes/log-bloat-autopsy.md))**:
   Debunked the "video ate my context" intuition on `session-001a`—the 231.3s 720p video took only **26.4K (10.7%)**, while raw `.log` reads consumed **108.7K (44.0%)** and 12 whole-file source reads consumed **74.4K (30.1%)**. Froze the 224-session baseline (`3,865` cmds, `12.0%` non-zero, `140` PS 5.1 quoting fails, `34` MSYS2 Python fails, `rg = 0` vs. `Select-String/Get-ChildItem = 710`, P90 peak `342.6K`, `18.1 tools/user-turn`).
2. **Minimal Tier A Validation ([notes/session-start-env-probe.md](notes/session-start-env-probe.md))**:
   Deployed [`modules/env-probe/session_env_probe.py`](../../modules/env-probe/session_env_probe.py) (~246 tokens, pure filesystem scan, zero hard blocks, zero static rules). Across the first 55-minute SDD run (`session-001b`, 1 coordinator + 7 workers, 196 turns):
   - **8/8 agents** injected cleanly; **0/86** env/quoting/PATH failures; `rg` adopted **100%** over `Select-String` (`10` vs. `0`); `here-string` used **10×**; `uv`/`Anaconda` used **54×**.
   - **Newly Exposed Ceiling**: 7 workers inheriting `xhigh` spent 3.72M new + 31.25M cached + 554K output tokens (~$24.2), re-reading core files 210 times (2.80 MB, 15.7% sliced) and triggering 3 `pytest -v` output truncations.

---

## 4. Explicitly Rejected Alternatives (Anti-Bloat Decisions)

| Candidate | Why It Is Popular Online | Why We Rejected / Deferred It |
| :--- | :--- | :--- |
| **AGY `Orchestrator`** | Splits Planner + Executor models | Cross-model handoffs break KV Prefix Cache reuse and add coordination turns. |
| **`context-mode` MCP** | Sandboxes tool outputs into SQLite FTS5 | Overlaps with native AGY `PostToolUse.overwriteResult` + local memory; forces non-native MCP calls. |
| **Global `Serena` / `CodeGraph` MCP** | LSP / Tree-sitter code navigation | Heavy Windows multi-language LSP overhead + persistent MCP schema tax on a 32.8K baseline; `rg` + slicing covers 90% of <100K-LOC repos. |
| **Caveman Mode** | Telegraphic ultra-short replies | Saves cheap output prose (<3% of context) while harming reasoning clarity. |
| **Global `RTK` Rewrite (Immediate)** | Compresses CLI stdout 60–90% | Risk of breaking complex Windows PowerShell 5.1 pipelines; defer until whitelist need is proven. |

---

## 5. Next Checkpoints & Follow-Up Topics

1. **2026-12-25 · 1-Week Cohort Regression**:
   Run `python auditors/audit_agy.py --compare topics/001-env-probe/data/baseline_2026-12-15.json` to close Topic 001 with multi-session statistical proof and confirm `tools/user-turn` has not regressed.
2. **Follow-Up Topics (Now Deployed)**:
   - **[Topic 002 · `read-fuse`](../002-read-fuse/README.md)**: Data-gated physical circuit breaker (`PostToolUse.overwriteResult`) replacing `>20KB` raw logs with Structural Log Profiles while keeping regular source code 100% pass-through.
   - **[Topic 004 · `subagent-scalpel`](../004-subagent-scalpel/REPORT.zh-CN.md)**: Dynamic tier routing (`T0–T3`), `PreToolUse` model gate, and zero-token epistemic blackbox receipts.
   - Install `fd` to retire the remaining `Get-ChildItem` directory scans.
