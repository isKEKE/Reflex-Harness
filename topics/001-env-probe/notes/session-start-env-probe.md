# Experiment 002: Minimal Tier A (`SessionStart` Dynamic Probe) & First 8-Agent SDD Validation

> **Backing Evidence (English-only)** · Synthesized in [Topic 001 Final Report](../REPORT.md)

- **Date**: 2026-12-15 → 2026-12-16 (Full 1-week aggregate review scheduled for `2026-12-25`)
- **Harness / Model**: Antigravity App `v2.41.1` / `gemini-4-neon-xhigh`
- **Target Validation Session**: `session-001b` (`sample-desktop-app` Iteration 005 multi-agent SDD implementation: 1 coordinator + 7 `sdd-worker` subagents)
- **Status**: `Observing` (Strong positive validation on first real run; collecting 1-week cohort)

---

## 1. Hypothesis

Commercial harnesses default to lowest-common-denominator tool guidance ("do not assume POSIX tools exist"), trapping power users in slow, error-prone fallbacks.

**Hypothesis**: Without adding any rigid prompt mandates or `PreToolUse`/`PostToolUse` blocking hooks, injecting a live ~246-token factual snapshot of the machine's actual local toolchain at `SessionStart` (verified CLIs on `PATH`, PowerShell 5.1 here-string note, MSYS2→Anaconda Python shadowing, WSL→Git Bash path) will cause strong models to **organically adopt faster tools and drive environment/quoting failures toward zero without introducing new behavioral inertia**.

---

## 2. Minimal Intervention (Tier A)

- Wired `modules/env-probe/session_env_probe.py` into `~/.gemini/config/hooks.json` under `SessionStart` (`timeout: 3`).
- **Explicitly untouched**: Zero `PreToolUse`/`PostToolUse` guards, zero `GEMINI.md` behavioral rules, zero system `PATH` edits, zero third-party MCPs.

---

## 3. Measured Results (`session-001b`: 55 Minutes · 1 Main + 7 Subagents)

### 3.1 Probe Injection & Environment Friction: Reduced to Zero

All **8 / 8** agents (main coordinator + 7 spawned workers) received `<local_env_capabilities>` cleanly.

| Metric | Pre-Probe Baseline (224 Sessions) | `session-001b` (8-Agent Aggregate) | Delta / Interpretation |
| :--- | :--- | :--- | :--- |
| Total commands / non-zero exits | `3,865` / 463 (12.0%) | `86` / 16 (18.6%) | All 16 non-zero exits were **legitimate dev-loop feedback** (13 pytest/ruff/phonetic assertions + 2 `rg` no-match + 1 missing legacy script) |
| **PS 5.1 quoting / parser failures** | **140 errors** | **0 errors** | **Eliminated** (10× organic `@' ... '@ \| python -` vs. only 1× `python -c`) |
| **MSYS2 Python pkg / SSL failures** | **34 errors** (26 + 8) | **0 errors** | **Eliminated** (50× `uv run` + 4× explicit `<FULL_PYTHON>`) |
| **Text search: `rg` vs. `Select-String`** | **`0` vs. `198` (0.0%)** | **`10` vs. `0` (100.0%)** | **100% organic switch** with zero prompt coercion |
| Directory listing (`Get-ChildItem`) | `512` | `9` | Still used for directory listing because `fd` is not yet installed |
| 46KB `read_file` truncs / Compacts | 57 / 37 | **0 / 0** | Prefix cache hit rate **84.8%–91.8%** (**89.4%** aggregate) |

### 3.2 Per-Agent Context Peak & Token Breakdown

| Agent | Role | Turns | Peak Ctx | New Input | Cached Read | Cache % | Output | `read_file` (Sliced) | Cmds (NZ) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `MAIN` (`session-001b`) | Coordinator + Verify | 44 | **374.8K** | 902.2K | 10.06M | 91.8% | 94.1K | 52 (19.2%) | 19 (6) |
| `SUB-1` (`sub-1`) | Wave 1 Core/Rust | 27 | 224.4K | 456.8K | 3.88M | 89.5% | 74.4K | 22 (13.6%) | 8 (1) |
| `SUB-2` (`sub-2`) | Wave 1 Desktop UI | 18 | 143.9K | 250.6K | 1.78M | 87.7% | 54.7K | 18 (16.7%) | 4 (0) |
| `SUB-3` (`sub-3`) | Wave 2.1 Intents | 19 | 129.5K | 224.2K | 1.47M | 86.7% | 34.7K | 25 (36.0%) | 5 (0) |
| `SUB-4` (`sub-4`) | Wave 2.1 Phonetic | 20 | 124.7K | 268.7K | 1.56M | 85.3% | 75.1K | 8 (0.0%) | 12 (3) |
| `SUB-5` (`sub-5`) | Wave 2.2 Resolver | 24 | **327.5K** | 656.8K | 5.28M | 88.9% | **102.0K** | 32 (6.2%) | 14 (2) |
| `SUB-6` (`sub-6`) | Wave 3.1 Chrome | 17 | 203.0K | 379.1K | 2.11M | 84.8% | 46.1K | 27 (3.7%) | 8 (0) |
| `SUB-7` (`sub-7`) | Wave 3.1 Win/Router | 27 | **281.9K** | 579.6K | 5.11M | 89.8% | 73.3K | 26 (19.2%) | 16 (4) |
| **Total** | **1 Main + 7 Subs** | **196** | — | **3.72M** | **31.25M** | **89.4%** | **554.4K** | **210 (15.7%)** | **86 (16)** |

At Neon API list pricing ($3 / $0.15 cached / $15 output), the full 8-agent SDD run equals **~$24.2** ($11.2 new input + $4.7 cached + $8.3 output).

---

## 4. Newly Exposed Ceiling (What Unblinding Alone Cannot Fix)

With environment friction eliminated, three deeper structural bottlenecks surfaced clearly:

1. **Uniform `xhigh` Inheritance Across All 7 Workers**: Every `sdd-worker` ran with `Model: inherit` (`gemini-4-neon-xhigh`), causing even scoped module workers (e.g. `SUB-5`) to burn 102K output tokens and hit 327.5K peak context.
2. **Repeated Whole-File Re-Reads Across Agents (210 reads / 2.80 MB, 15.7% sliced)**:
   - `main.py` (935L) read **9×** across 5 agents;
   - `context.md` / `project-map.md` / `plan-index.md` read **8×** (once per agent);
   - `native_controller.ts` (501L) read **6×** across 4 agents; `assembler.py`, `single_focus.py`, `models.py`, and `plugin.py` each read **5×**.
   - **Key takeaway**: `SessionStart` unblinding removes *tooling ignorance*, not Neon's default appetite for reading full files under a 46KB `read_file` cap.
3. **Unfiltered `pytest -v` Output Truncation**: The coordinator ran `pytest -v` 4 times during final verification (`step 145 / 148 / 151`), hitting tool-output truncation 3 times.

---

## 5. Verdict & Next Steps

- **Verdict**: **Keep** `local-env-probe`—~246 tokens eliminated 100% of shell/quoting/PATH friction and shifted text search to 100% `rg` with zero coercive rules.
- **Next Milestone**: Continue Minimal Tier A unmodified until **2026-12-25**, run `auditors/audit_agy.py --compare topics/001-env-probe/data/baseline_2026-12-15.json`, then follow up in Topic 002 (`read-fuse`) and Topic 004 (`subagent-scalpel`).
