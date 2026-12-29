# Topic 002: Tiered Physical Read Fuse (`read-fuse`)

**Full Reports**: [English Report](REPORT.md) · [简体中文报告](REPORT.zh-CN.md) · [`data/compare_2026-12-29.json`](data/compare_2026-12-29.json)

> **Status**: `Validated` *(13-day `425`-session post-deploy cohort verified via [`auditors/audit_read_fuse.py`](../../auditors/audit_read_fuse.py))*  
> **Module**: [`modules/read-fuse/read_fuse.py`](../../modules/read-fuse/read_fuse.py) · [Module README](../../modules/read-fuse/README.md) · [Test Suite](../../tests/test_read_fuse.py)  
> **Origin**: Triggered directly by the ceiling exposed in [Topic 001](../001-env-probe/REPORT.md) (`108.7K` tokens burned on raw `.log` swallows in a single turn).

## Summary

- **Problem**: `SessionStart` capability unblinding eliminated shell/PATH errors, but did not stop raw full-file reads of large `.log` / `.jsonl` / minified assets or blind mid-file truncations on giant source files (`> 800 lines` / `> 44 KB`).
- **Intervention**: Deployed `PostToolUse.overwriteResult` physical circuit breaker [`read_fuse.py`](../../modules/read-fuse/read_fuse.py) with three strict tracks:
  - **Track A** (logs, streaming data, lockfiles, minified assets `> 20 KB` / `> 40 KB`): replaces bare full reads or `> 250`-line slices with a ~5 KB Structural Log Profile (timeline anchors, message templates, error/warn index, head/tail).
  - **Track B** (regular source code & docs `<= 800 lines` & `<= 44 KB`): 100% pass-through (`{}`).
  - **Track C** (monolith source / giant docs `> 800 lines` or `> 44 KB` without explicit line range): replaces blind mid-file truncation with an AST/regex/Markdown structural outline (`Lstart-Lend`) + top 30 lines.
- **Verified Outcome (`425` post-deploy sessions, `8,011` reads)**: **`98.58%`** pass-through rate (`114` surgical triggers: `85` Track C outlines + `29` Track A log profiles), **`-31.5%`** drop in `46 KB` truncations per 1,000 reads (`13.86 → 9.49`), and **`-96.1%`** payload compression (`9.46 MB → 371.8 KB`, `~2.27M` conservative tokens saved). See [REPORT.md](REPORT.md) / [REPORT.zh-CN.md](REPORT.zh-CN.md).
