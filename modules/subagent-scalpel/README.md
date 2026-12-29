# Module: `subagent-scalpel` (Dynamic Tier Routing, Physical Gate & Epistemic Blackbox)

> **Topic**: [Topic 004 · Subagent Scalpel](../../topics/004-subagent-scalpel/REPORT.md) ([简体中文](../../topics/004-subagent-scalpel/REPORT.zh-CN.md))  
> **Hook Events**: `PreInvocation` (`subagent_router_probe.py`, `subagent_blackbox.py`), `PreToolUse` (`subagent_gate.py`, matcher `invoke_subagent`)  
> **Dependencies**: Python 3.10+ stdlib only

## Components

1. **`model_policy.example.json`** *(deploy copy as `~/.gemini/config/subagent-scalpel/model_policy.json`)*:
   - Decouples abstract semantic tiers (`T0_fast_exec` → `T3_flagship_max`) and `banned` patterns from volatile per-harness model+effort strings (`agy`, `codex`, `pi`, `claude-code`).
2. **`subagent_router_probe.py`** (`PreInvocation`, `2,219 chars` / `~554 tokens` once per compaction epoch via `--harness agy --inspect`\*):
   - AGY `SessionStart` returns `{}` and `PreInvocation` strictly verifies hook-level `lastUserInput` or a top-level structured JSON `type == "USER_INPUT"` record (eliminating cross-boundary raw-byte false positives when child subagents read code/logs containing literal markers). Injects `<subagent_model_routing>` once on Turn 1 and once after each main-session `CHECKPOINT`.
   - Emits a passive 0-model-token `metadata.user_markdown` drift notice when an unobserved concrete model appears (never auto-switches onto unverified releases).
   - *\*Token measurement note: The injected `<subagent_model_routing>` block is `2,219 chars` (`~554 tokens` at 4 chars/tok); full `--inspect` CLI stdout including its 2 diagnostic header lines is `2,336 chars` (`~584` if headers are mistakenly included), and AGY's runtime `<SYSTEM_MESSAGE>` envelope wraps it to `2,464 chars` (`~616 tokens`).*
3. **`subagent_gate.py`** (`PreToolUse` on `invoke_subagent`):
   - Hard `deny` on `banned` model patterns across all subagent types;
   - Hard `deny` when `Model` is omitted on work subagents (`browser` & `image-generator` pass through);
   - Native AGY `ask` wallet guardrail at `>= 3` concurrent `T2/T3` flagships (`T0/T1` auto-run silently);
   - Native AGY `ask` reverse-pollution guardrail at `>= 3` concurrent uncapped read-only `research` subagents.
4. **`subagent_blackbox.py`** (`PreInvocation`, `< 2 ms` fast path):
   - Zero-LLM-token epistemic receipt (`<subagent_blackbox_index>`) on newly arrived child replies (`sender=<child-uuid>`), reporting resolved model, token spend, read/media/cmd/write coverage, objective red flags (`HIDDEN_ERRORS`, `ZERO_TOOL_GROUNDING`, `LIGHT_MODEL_NO_DISK_ARTIFACT`, `BLOAT_REPLY`), and `rg -n` drill-down paths.
   - Once-per-epoch `<context_pressure_signal>` between `260K` and `440K` tokens nudging bulky work to `T0/T1` subagents.

## Quick CLI Inspection

```powershell
python .\modules\subagent-scalpel\subagent_router_probe.py --harness agy --inspect
python .\modules\subagent-scalpel\subagent_gate.py --harness agy --inspect-args '{"TypeName":"self","Role":"Test","Model":"Gemini Carbon (High)"}'
python .\modules\subagent-scalpel\subagent_blackbox.py --inspect path\to\parent_transcript.jsonl
```
