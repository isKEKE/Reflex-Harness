# Topics Index

All empirical Reflex-Harness tuning topics live under `topics/<NNN-slug>/` as self-contained dossiers (final reports, experiment notes under `notes/`, and frozen baseline/compare JSONs under `data/`). Use [`TEMPLATE.md`](TEMPLATE.md) when starting a new topic.

> **Maturity legend:** `Validated` = before/after empirical cohort proof completed; `Routing Validated · Re-Audit Pending` = primary routing hypothesis validated on cohort data while a surfaced bug fix awaits post-deploy re-audit.

| Topic | Module | Scope | Status | Entry Point |
| :---: | :--- | :--- | :---: | :--- |
| **001** | [`env-probe`](../modules/env-probe/) | **SessionStart Capability Unblinding** — 224→437 session 14-day `--compare` proof (`cmd_fail 12.0%→8.3%`, `tools/user-turn 18.1→15.0`), WindowsApps 0-byte alias filter & L0/L1 non-PATH discovery | `Validated` | [REPORT.md](001-env-probe/REPORT.md) · [REPORT.zh-CN.md](001-env-probe/REPORT.zh-CN.md) · [`data/`](001-env-probe/data/) |
| **002** | [`read-fuse`](../modules/read-fuse/) | **Tiered Physical Read Fuse** — 425-session post-deploy cohort (`98.58%` pass-through, `114` triggers, `-96.1%` payload compression, `-31.5%` 46KB truncation rate) | `Validated` | [REPORT.md](002-read-fuse/REPORT.md) · [REPORT.zh-CN.md](002-read-fuse/REPORT.zh-CN.md) · [`data/`](002-read-fuse/data/) |
| **003** | [`compaction-unblind`](../modules/compaction-unblind/) | **Post-Compaction Unblinding & Runway Nudge** — 11-session 512K compaction autopsy, epoch-scoped recovery after `CHECKPOINT` & 0-token `440K` `/compact` nudge | `Validated · Active` | [REPORT.zh-CN.md](003-compaction-unblind/REPORT.zh-CN.md) |
| **004** | [`subagent-scalpel`](../modules/subagent-scalpel/) | **Subagent Scalpel** — 538→121 session `--compare` (`default/inherit 86.4%→0.0%`, `Helium 0→17`, `>=6K` replies `21→2`), `PreToolUse` gate, blackbox receipts & structured-record leak fix | `Routing Validated · Re-Audit Pending` | [REPORT.md](004-subagent-scalpel/REPORT.md) · [REPORT.zh-CN.md](004-subagent-scalpel/REPORT.zh-CN.md) · [`data/`](004-subagent-scalpel/data/) |
