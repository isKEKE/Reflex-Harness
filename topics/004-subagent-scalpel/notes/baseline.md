# Topic 004 Baseline Notes: Subagent Scalpel — Dynamic Tier Routing, Physical Gate & Epistemic Blackbox Receipts

> **Synthesized in**: [Topic 004 Report (EN)](../REPORT.md) · [简体中文](../REPORT.zh-CN.md) · **Module**: [`modules/subagent-scalpel/`](../../../modules/subagent-scalpel/)

- **Date**: 2026-12-25
- **Harness / Model**: Antigravity App / Gemini 4 Neon (`xhigh` / `high`) + Helium (`low` / `medium` / `high`) + Hydrogen (`flash`)
- **Environment**: Windows 11, PowerShell 5.1 (UTF-8), Python stdlib only
- **Status**: `Routing Validated · Leak Fix Pending Post-Deploy Re-Audit` *(538-session baseline frozen; 4-day 121-session `--compare` completed on `2026-12-29`)*

## 1. Trigger & Hypothesis

**Trigger**: Manual audit of AGY transcripts revealed four coupled subagent inefficiencies:
1. Subagents (outside AGY's built-in `browser` routing) were triggered almost exclusively by explicit human prompting rather than proactive orchestrator delegation.
2. **86.4%** (`70/81`) of work subagent calls omitted `Model` or defaulted to `inherit`, pulling parent `xhigh` flagship pricing onto deterministic builds/ops while leaving high-value MoE tiers (`Gemini Helium Low/Medium/High`) completely unused (`0` calls).
3. **48.8%** (`39/80`) of work subagent children encountered hidden command/tool errors inside isolated runs, and **21** replies exceeded 6,000 chars (max **19,177 chars**) — creating both **context reverse-pollution** and **epistemic half-truth contamination** (frontier main models accept flawed subagent conclusions at >90% rates unless objective coverage receipts are exposed).
4. Hardcoding model names inside static rules/skills fossilizes across new releases, bad model regressions (e.g., quota-burn bugs on `Gemini Carbon*` or broken releases like `gpt-6.2-astra`), and cross-harness migrations (`AGY` / `Codex` / `Pi` / `Claude Code`).

**Hypothesis**: Decoupling abstract semantic tiers (`T0–T3`) + dispatch reflex from a hot-editable `model_policy.json`, paired with a `PreToolUse` physical gate (`subagent_gate.py`) and a zero-LLM-token `PreInvocation` epistemic receipt probe (`subagent_blackbox.py`), will:
- Cut default/omitted flagship inheritance on work subagents from **86.4% → < 25%**;
- Enforce **0%** accidental banned-model (`Gemini Carbon*`) execution;
- Surface hidden child errors and O(1) drill-down coordinates with zero LLM verification tax unless red-flagged or load-bearing;
- Eliminate `>= 6K` char prose reverse-pollution from read-only batches.

## 2. Baseline Telemetry (Before)

Frozen snapshot: [`data/subagent_baseline_2026-12-25.json`](../data/subagent_baseline_2026-12-25.json) (538 AGY transcripts scanned):

| Metric | Baseline (2026-12-25) |
| :--- | :---: |
| Sessions scanned / Orchestrator sessions | `538` / `43` |
| Total `invoke_subagent` calls (`work` non-browser/non-image) | `235` (`81` work) |
| Work subagents defaulting to `<omitted>` or `inherit` | `70 / 81` (**`86.4%`**) |
| Work subagents explicitly routed to light/MoE tiers | `11 / 81` (**`13.6%`**) |
| Work subagents with explicit flagship effort (`Neon High` vs `XHigh`) | `0 / 81` (**`0.0%`**) |
| Work children encountering hidden internal tool/cmd errors | `39 / 80` (**`48.8%`**) |
| Work children writing disk artifacts | `60 / 80` (`75.0%`) |
| Oversized replies (`>= 6,000` chars) / Max reply size | `21` / `19,177 chars` |
| Light work subagent cold-start floor (min / median fresh input) | `16,931` / `33,642 tokens` |
| Child token ledger (`hydrogen_flash` n=159 vs `neon` n=70) | `15.3M in / 111.6M cache` vs `17.2M in / 175.2M cache` |

## 3. Intervention (Minimal & Reversible)

Deployed globally to `~/.gemini/config/subagent-scalpel/` and wired into `~/.gemini/config/hooks.json` (zero third-party dependencies):

1. **`modules/subagent-scalpel/model_policy.example.json` → `~/.gemini/config/subagent-scalpel/model_policy.json`**:
   - Active AGY mapping:
     - `T0_fast_exec`: `Gemini Helium (Low)`
     - `T1_moe_scout`: `Gemini Helium (Medium)`
     - `T1_moe_deep`: `Gemini Helium (High)`
     - `T2_flagship`: `Gemini Neon (High)`
     - `T3_flagship_max`: `Gemini Neon (XHigh)`
     - `banned`: `Gemini Carbon*`, `Orchestrator (Carbon)`
   - Includes cross-harness sections (`codex`, `pi`, `claude-code`) and `known_observed_models` for passive zero-token drift alerts.
2. **`modules/subagent-scalpel/subagent_router_probe.py` (`PreInvocation`, `2,219 chars` / `~554 tokens` once per compaction epoch)**:
   - *Measured budget*: `--harness agy --inspect` emits `2,219 chars` (`~554 tokens` at 4 chars/tok) for the `<subagent_model_routing>` block itself (total `--inspect` stdout with 2 CLI header lines is `2,336 chars` / `~584`, which explained an earlier cross-repo note).
   - AGY `SessionStart` returns `{}`; `PreInvocation` strictly verifies hook-level `lastUserInput` or a top-level structured JSON `type == "USER_INPUT"` record (fixing the raw-byte false-positive leak observed during the first 4 days).
   - Injects `<subagent_model_routing>` once on Turn 1 and once after each main-session `CHECKPOINT` compaction, explicitly authorizing exact `(Model, Effort)` selection, 4 proactive dispatch triggers, concurrency ladder, and conditional load-bearing spot-checks.
   - Emits a 0-model-token `metadata.user_markdown` drift notice if an unobserved concrete model appears (never auto-switches tiers onto unverified releases).
3. **`modules/subagent-scalpel/subagent_gate.py` (`PreToolUse`, `matcher: "invoke_subagent"`)**:
   - Hard `deny` on `banned` patterns across all types;
   - Hard `deny` when `Model` is omitted on work subagents (`browser` & `image-generator` pass through untouched);
   - Native AGY `ask` wallet guardrail when concurrent `T2/T3` flagship fan-out reaches `>= 3` in a burst (`T0/T1` auto-allow silently);
   - Native AGY `ask` guardrail when `>= 3` concurrent uncapped read-only `research` subagents fire.
4. **`modules/subagent-scalpel/subagent_blackbox.py` (`PreInvocation`, `< 2 ms` fast path)**:
   - Zero-LLM-token audit of newly returned child transcripts (`sender=<child-uuid>`), emitting `<subagent_blackbox_index>` with resolved model, token spend, read/media/cmd/write coverage, objective red flags (`HIDDEN_ERRORS`, `ZERO_TOOL_GROUNDING`, `LIGHT_MODEL_NO_DISK_ARTIFACT`, `BLOAT_REPLY`), and `rg -n` drill-down path to `transcript_full.jsonl`.
   - Once-per-epoch `<context_pressure_signal>` when main context crosses `260K` tokens (below `compaction_unblind`'s `440K` pre-compact warning).

**Explicitly NOT touched**:
- No heavy Swarm daemon or persistent multi-agent message board;
- No forced every-time verification loop (avoids unnecessary verification/reread tax on clean deterministic runs);
- Existing `session_env_probe.py`, `compaction_unblind.py`, and `read_fuse.py` remain untouched.

## 4. Measured Results (After — 4-Day Cohort, `2026-12-29`)

Snapshot: [`data/compare_2026-12-29.json`](../data/compare_2026-12-29.json) (`121` post-deploy sessions, `2` empty brain dirs gracefully skipped, `42` work subagent calls, `60` total children):

| Metric | Baseline (`2026-12-25`) | Post-Deploy (`2026-12-29`) | Delta |
| :--- | :---: | :---: | :---: |
| Work `default_or_inherit_pct` | `86.4%` (`70/81`) | **`0.0%`** (`0/42`) | **`-86.4 pp`** |
| Work `explicit_light_pct` (`Helium`) | `13.6%` (`11/81`, `0` Helium) | **`40.5%`** (`17/42`, `17` Helium) | **`+26.9 pp`** |
| Work `explicit_flagship` | `0` | **`25`** (`Neon High`) | **`+25`** |
| Disk artifact rate (`wrote_disk_pct`) | `75.0%` (`60/80`) | **`88.1%`** (`37/42`) | **`+13.1 pp`** |
| Oversized replies (`>= 6,000` chars) | `21` (`26.3%`) | **`2`** (`4.8%`) | **`-19`** |
| Genuine parent `blackbox_active_sessions` | `0` | **`20`** (`20/22` orchestrators) | **`+20`** |
| Child `l0_memory_leaks` | `138 / 229` (`60.3%`) | **`0 / 60`** (`0.0%`) | **`-60.3 pp`** |
| Child `router_probe_leaks` / `blackbox_leaks` | `0 / 229` | **`11 / 60`** (`18.3%`) *(pre-fix)* | Caught raw-byte bug; fixed in code |

## 5. Newly Exposed Ceiling & Verdict

- **Routing & Gate**: **`Validated`** — `default/inherit` hit `0.0%`, `Helium` adoption climbed to `40.5%` (`17` children), `Carbon` remained `0`, and `audit_agy.py --compare` confirmed `tools/user-turn` improved (`18.1 → 15.0`).
- **Isolation Fix Pending Post-Deploy Re-Audit**: The `11/60` pre-fix `router_probe_leaks` and `blackbox_leaks` were caused by raw byte scanning (`b'"USER_INPUT"'` / `b"<USER_REQUEST>"`) matching literals inside child tool outputs/arguments. Fixed via structured JSON record checks (`type == "USER_INPUT"`) and locked down in `tests/test_subagent_scalpel.py`; re-run `audit_subagents.py --since <deploy-ts>` after syncing hooks to confirm `0/N`.
