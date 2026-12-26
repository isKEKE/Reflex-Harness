# Module: `compaction-unblind` (Post-Compaction Unblinding & Runway Nudge)

> **Topic**: [Topic 003 · 512K 压缩尸检与防失忆报告](../../topics/003-compaction-unblind/REPORT.zh-CN.md)  
> **Hook Events**: `PreInvocation` (AGY)  
> **Dependencies**: Python 3.10+ stdlib only

## What It Does

`compaction_unblind.py` eliminates post-compaction false confidence and warns ahead of AGY's auto-compaction blind window — with zero semantic guessing:

- **Fast path, compact log resolution & main-session gate**: Prefers sibling compact `transcript.jsonl` over `transcript_full.jsonl` (~40% less I/O), uses a `< 1 ms` raw-byte check for `"CHECKPOINT"`, explicitly ignores `# Browser Session Checkpoint` browser subagents, and enforces one-shot injection per compaction epoch.
- **Epoch-scoped zero-semantics topology extraction**: Pure in-memory scan (zero network/SMB `stat` calls). Filters ephemeral `browser_evidence` screenshots, scopes evicted tool-read media counts and directory slots (capped at 6 dirs) to the current compaction epoch while keeping persistent user uploads across epochs, and surfaces recently edited files (up to 5) plus active read-only skills/anchors (`SKILL.md`, `AGENTS.md`, `PROJECT.md`, `plan.md`, `pipeline_state.json`, up to 5).
- **Adaptive two-track notice**: Emits a compact text/code coordinate card when `0` media were consumed, or a multimodal unblind notice reporting exact current-epoch evicted modality counts when `>= 1` media were consumed.
- **Pre-Compaction Runway Nudge (0 model tokens)**: Once per epoch when a human main session's latest `PLANNER_RESPONSE` crosses `440K` tokens (~86% of AGY's ~512K ceiling), emits a 1-line inline `metadata.user_markdown` hint (`systemMessage: ""`) suggesting a clean manual `/compact`.

## Offline Inspection

```powershell
python .\modules\compaction-unblind\compaction_unblind.py --inspect path\to\transcript.jsonl --simulate
```
