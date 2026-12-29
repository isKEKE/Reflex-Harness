# Topic 004: Subagent Scalpel — Dynamic Tier Routing, Physical Gate & Epistemic Blackbox

**English** · [简体中文](REPORT.zh-CN.md) · [Baseline Notes](notes/baseline.md) · [All Reports](../README.md) · [README](../../README.md)

> **Topic Scope**: Upgrading subagents into an automatic, quota-disciplined scalpel without adding heavy persistent Swarms—decoupling tier routing via `model_policy.json`, gating omitted/banned models at `PreToolUse`, and exposing zero-LLM-token epistemic execution receipts (`<subagent_blackbox_index>`) on child replies.
>
> **Backing Evidence**: [`data/subagent_baseline_2026-12-25.json`](data/subagent_baseline_2026-12-25.json) · [`data/compare_2026-12-29.json`](data/compare_2026-12-29.json) · [`auditors/audit_subagents.py`](../../auditors/audit_subagents.py) · [`tests/test_subagent_scalpel.py`](../../tests/test_subagent_scalpel.py)
>
> **Status**: `Routing Validated · Leak Fix Pending Post-Deploy Re-Audit` *(4-day `121`-session cohort verified on `2026-12-29`: work `default/inherit` cut `86.4% → 0.0%`; live child-hook byte-scan leak caught in cohort audit and root-cause fixed via structured JSON record checks, awaiting post-fix re-audit)*

---

## 1. Before vs. After Cohort Scorecard (`538` Baseline vs. `121` Post-Deploy Sessions)

Measured via `python auditors/audit_subagents.py --compare topics/004-subagent-scalpel/data/subagent_baseline_2026-12-25.json --save-compare topics/004-subagent-scalpel/data/compare_2026-12-29.json`:

| Metric | Baseline (`538` Sessions · `2026-12-25`) | Post-Deploy (`121` Sessions · `2026-12-29`) | Delta / Verdict |
| :--- | :---: | :---: | :--- |
| **Work Subagent Calls (non-browser/image)** | `81` | `42` | Real production orchestrations (`22` orchestrators) |
| **Work `default` / `inherit` Rate** | `70 / 81` (`86.4%`) | **`0 / 42` (`0.0%`)** | **`-86.4 pp`** — silent `xhigh` inheritance eliminated |
| **Work Explicit Light/MoE Rate (`Helium`)** | `11 / 81` (`13.6%`, `0` Helium) | **`17 / 42` (`40.5%`, `17` Helium)** | **`+26.9 pp`** — `Helium` MoE organically adopted |
| **Work Explicit Flagship Effort (`Neon High`)** | `0 / 81` (`0.0%`) | **`25 / 42` (`59.5%`)** | Explicit tier selection active; `0` banned `Carbon` calls |
| **Disk Artifact Write Rate** | `60 / 80` (`75.0%`) | **`37 / 42` (`88.1%`)** | **`+13.1 pp`** |
| **Oversized Prose Replies (`>= 6,000` chars)** | `21 / 80` (`26.3%`, max `19,177 ch`) | **`2 / 42` (`4.8%`, max `21,592 ch`)** | **`-21.5 pp`** (both residual `>= 6K` came from read-only `research`) |
| **Genuine Parent Blackbox Active Sessions** | `0` | **`20`** (`20 / 22` orchestrators) | Epistemic receipts active in production |
| **Child Hook Hygiene · L0 Memory Leaks** | `138 / 229` (`60.3%`) | **`0 / 60` (`0.0%`)** | Zero personal-memory leakage into children |
| **Child Hook Hygiene · Router / Blackbox Leaks** | `0 / 229` | **`11 / 60` (`18.3%`)** *(pre-fix window)* | **Caught live bug** (raw byte scan); fixed in code, awaiting re-audit |
| **Auditor Resilience (Empty Brain Dirs)** | Crash (`FileNotFoundError`) | **`2` skipped cleanly** (`0` crashes) | Fixed (graceful skip + `skipped_missing_transcript` counter) |

---

## 2. Four Thin Components (Stdlib Python Only)

1. **Hot-Editable Policy SSOT · `model_policy.json`** (template: [`modules/subagent-scalpel/model_policy.example.json`](../../modules/subagent-scalpel/model_policy.example.json))  
   - Decouples stable abstract tiers (`T0_fast_exec` → `T3_flagship_max`) and `banned` patterns from volatile per-harness model+effort strings (`agy`, `codex`, `pi`, `claude-code`).
   - Current AGY mapping: `T0_fast_exec` = `Gemini Helium (Low)`, `T1_moe_scout` = `Gemini Helium (Medium)`, `T1_moe_deep` = `Gemini Helium (High)`, `T2_flagship` = `Gemini Neon (High)`, `T3_flagship_max` = `Gemini Neon (XHigh)`; hard-banned: `Gemini Carbon*`, `Orchestrator (Carbon)`.
2. **Routing & Dispatch Reflex Probe · [`modules/subagent-scalpel/subagent_router_probe.py`](../../modules/subagent-scalpel/subagent_router_probe.py)** (`PreInvocation`, **`2,219 chars` / `~554 tokens`** once per compaction epoch)  
   - *Measured token calibration*: `python modules/subagent-scalpel/subagent_router_probe.py --harness agy --inspect` renders exactly **`2,219 chars`** (`~554 tokens` at 4 chars/tok) for the `<subagent_model_routing>` block itself. *(An earlier cross-repo audit cited `2,336 chars` / `~584 tok` by accidentally measuring full `--inspect` CLI stdout including its 2 diagnostic header lines `# Policy:` / `# Harness:`; AGY's runtime `<SYSTEM_MESSAGE>` wrapper brings stored transcript text to `2,464 chars` / `~616 tok`.)*
   - AGY `SessionStart` returns `{}`; `PreInvocation` strictly checks hook-level `lastUserInput` or a top-level structured JSON record with `type == "USER_INPUT"` before injecting.
   - Passive zero-model-token drift notice (`metadata.user_markdown`) surfaces unobserved models without auto-switching tiers.
3. **Physical Pre-Dispatch Gate · [`modules/subagent-scalpel/subagent_gate.py`](../../modules/subagent-scalpel/subagent_gate.py)** (`PreToolUse`, `matcher: "invoke_subagent"`)  
   - Hard `deny` on `banned` patterns across all types; hard `deny` when `Model` is omitted on work subagents (`browser` and `image-generator` pass through); native AGY `ask` wallet guardrail at `>= 3` concurrent `T2/T3` flagships and `>= 3` concurrent uncapped read-only `research` subagents.
4. **Zero-Token Epistemic Receipt & 260K Pressure Hook · [`modules/subagent-scalpel/subagent_blackbox.py`](../../modules/subagent-scalpel/subagent_blackbox.py)** (`PreInvocation`, `< 2 ms` fast path)  
   - Audits newly returned child transcripts (`sender=<child-uuid>`) and injects `<subagent_blackbox_index>` showing resolved model, token spend, read/media/cmd/write coverage, objective red flags (`HIDDEN_ERRORS`, `ZERO_TOOL_GROUNDING`, `LIGHT_MODEL_NO_DISK_ARTIFACT`, `BLOAT_REPLY`), and `rg -n` drill-down path.
   - Emits once-per-epoch `<context_pressure_signal>` between `260K` and `440K` tokens.

---

## 3. Defects Caught & Fixed by Cohort Telemetry

1. **Cross-Boundary Byte-Scan Leak (11 / 60 children during `2026-12-25`–`12-29`)**:  
   - *Root Cause*: Early versions of `subagent_router_probe.py` and `subagent_blackbox.py` checked `b'"USER_INPUT"' in raw or b"<USER_REQUEST>" in raw` against raw transcript bytes. Whenever a child subagent read source code or ran `rg` containing those literal strings, it was misclassified as a human main session and injected with both `<subagent_model_routing>` and `<subagent_blackbox_index>` (confirmed on all `11 / 11` leaked child transcripts, which had `0` real `USER_INPUT` records).
   - *Fix*: Replaced raw substring checks with structured JSONL top-level record verification (`obj.get("type") == "USER_INPUT"`) plus complete open/close tag validation for `<subagent_model_routing>` and `<context_pressure_signal>`, locked down with regression tests in [`tests/test_subagent_scalpel.py`](../../tests/test_subagent_scalpel.py).
2. **Auditor Empty-Directory Crash & Receipt Counter Skew**:  
   - *Root Cause*: `audit_subagents.py` called `tf.stat().st_mtime` without `OSError` protection (failing on empty/vanished brain dirs missing `transcript.jsonl`) and matched `<subagent_blackbox_index>` by bare opening tag (double-counting the prose mention inside `<subagent_model_routing>`).
   - *Fix*: Safely enumerates `brain_dir` with `try/except OSError`, records `skipped_missing_transcript`, requires complete receipt markers for `blackbox_active_sessions`, and tracks `blackbox_leaks` separately under `hook_telemetry_in_children`.

---

## 4. Verification Runbook

```powershell
# Compare post-fix cohort against baseline and save aggregate snapshot
python .\auditors\audit_subagents.py --compare .\topics\004-subagent-scalpel\data\subagent_baseline_2026-12-25.json --save-compare .\topics\004-subagent-scalpel\data\compare_2026-12-29.json

# Verify exact routing block char/token count
python .\modules\subagent-scalpel\subagent_router_probe.py --harness agy --inspect
```
