# Topic NNN: <Short Title>

- **Date**: YYYY-MM-DD
- **Module**: `modules/<module-name>/`
- **Harness / Model**: e.g. Antigravity App / Gemini 4 Neon (`high` / `xhigh`)
- **Environment**: e.g. Windows 11, PowerShell 5.1 (UTF-8)
- **Status**: `Observing` | `Validated (Keep)` | `Tuned` | `Reverted`

> Suggested layout inside `topics/<NNN-slug>/`:
> - `REPORT.md` / `REPORT.zh-CN.md` — synthesized analysis & review runbook
> - `notes/` — raw experiment notes or hypotheses
> - `data/` — frozen baseline & `--compare` telemetry JSON snapshots

## 1. Trigger & Hypothesis

What real failure mode or cost spike triggered this topic, and what is our falsifiable hypothesis?

## 2. Baseline Telemetry (Before)

Exact metrics from `auditors/` before any intervention (freeze snapshot into `data/`).

## 3. Intervention (Minimal & Reversible)

Exact module change introduced (and explicitly what we chose **not** to touch to avoid creating new inertia).

## 4. Measured Results (After)

Exact Before vs After numbers, including anti-inertia checks (`tools/user-turn`, cache hit rate, retry loops).

## 5. Newly Exposed Ceiling & Verdict

What did this intervention solve, what boundary did it expose next, and what is our verdict (`Keep` / `Tune` / `Revert`)?
