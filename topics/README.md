# Topics Index

All empirical Reflex-Harness tuning topics live under `topics/<NNN-slug>/` as self-contained dossiers (final reports, experiment notes under `notes/`, and frozen baseline JSONs under `data/`). Use [`TEMPLATE.md`](TEMPLATE.md) when starting a new topic.

> **Maturity legend:** `Validated` = before/after empirical proof completed; `Telemetry Pending` / `Experimental · Early Deploy` = working code + design/baseline published early, full post-deploy validation still underway.

| Topic | Module | Scope | Status | Entry Point |
| :---: | :--- | :--- | :---: | :--- |
| **001** | [`env-probe`](../modules/env-probe/) | **SessionStart Capability Unblinding** — 247K log-bloat diagnosis, 224-session baseline, zero-rule live env probe & 8-agent SDD proof | `Validated · Observing` | [REPORT.md](001-env-probe/REPORT.md) · [REPORT.zh-CN.md](001-env-probe/REPORT.zh-CN.md) |
| **002** | [`read-fuse`](../modules/read-fuse/) | **Tiered Physical Read Fuse** — Structural Log Profile for `>20KB` logs & AST outline for monolith files, 100% pass-through on regular code | `Deployed · Telemetry Pending` | [README.md](002-read-fuse/README.md) |
| **003** | [`compaction-unblind`](../modules/compaction-unblind/) | **Post-Compaction Unblinding & Runway Nudge** — 11-session 512K compaction autopsy, epoch-scoped recovery after `CHECKPOINT` & 0-token `440K` `/compact` nudge | `Validated · Active` | [REPORT.zh-CN.md](003-compaction-unblind/REPORT.zh-CN.md) |
| **004** | [`subagent-scalpel`](../modules/subagent-scalpel/) | **Subagent Scalpel** — 538-session baseline, `model_policy.json` (`T0–T3` + banned blocklist), `PreToolUse` gate & zero-token epistemic blackbox receipts | `Experimental · Early Deploy` | [REPORT.zh-CN.md](004-subagent-scalpel/REPORT.zh-CN.md) · [notes/baseline.md](004-subagent-scalpel/notes/baseline.md) |
