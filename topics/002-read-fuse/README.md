# Topic 002: Tiered Physical Read Fuse (`read-fuse`)

> **Status**: `Deployed · Telemetry Pending` *(working module deployed; formal before/after cohort report not yet published)*  
> **Module**: [`modules/read-fuse/read_fuse.py`](../../modules/read-fuse/read_fuse.py) · [Module README](../../modules/read-fuse/README.md)  
> **Origin**: Triggered directly by the ceiling exposed in [Topic 001](../001-env-probe/REPORT.md) (`108.7K` tokens burned on raw `.log` swallows in a single turn).

## Summary

- **Problem**: `SessionStart` capability unblinding eliminated shell/PATH errors, but did not stop raw full-file reads of large `.log` / `.jsonl` / minified assets or blind mid-file truncations on giant source files (`> 800 lines` / `> 44 KB`).
- **Intervention**: Deployed `PostToolUse.overwriteResult` physical circuit breaker [`read_fuse.py`](../../modules/read-fuse/read_fuse.py) with three strict tracks:
  - **Track A** (logs, streaming data, lockfiles, minified assets `> 20 KB` / `> 40 KB`): replaces bare full reads or `> 250`-line slices with a ~5 KB Structural Log Profile (timeline anchors, message templates, error/warn index, head/tail).
  - **Track B** (regular source code & docs `<= 800 lines` & `<= 44 KB`): 100% pass-through (`{}`).
  - **Track C** (monolith source / giant docs `> 800 lines` or `> 44 KB` without explicit line range): replaces blind mid-file truncation with an AST/regex/Markdown structural outline (`Lstart-Lend`) + top 30 lines.
- **Next**: Add dedicated before/after telemetry report here if Track A/C thresholds need tuning.
