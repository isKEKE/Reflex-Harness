# Module: `env-probe` (Live Environment Unblinding)

> **Topic**: [Topic 001 · SessionStart Capability Unblinding](../../topics/001-env-probe/REPORT.md) ([简体中文](../../topics/001-env-probe/REPORT.zh-CN.md))  
> **Hook Events**: `SessionStart`, `PreInvocation` (AGY post-compaction recovery)  
> **Dependencies**: Python 3.10+ stdlib only

## What It Does

`session_env_probe.py` injects a compact (~246-token), strictly factual snapshot of the local toolchain at session startup so strong models can organically adopt faster CLIs and avoid shell/PATH traps without rigid behavioral mandates:

- **Live `SessionStart` snapshot**: Scans `PATH` for curated non-interactive friction reducers & safety brakes (`rg`, `fd`, `jq`, `sqlite3`, `7z`, `ffmpeg`, `ffprobe`, `gitleaks`, `uv`, `pytest`, `git`, `node`, `bun`, `cargo`, etc. — deliberately excluding human TUIs, detour/rewrite tools, and destructive infra), workspace `.venv`, Windows MSYS2/MinGW Python PATH shadowing, and Git Bash vs. WSL `bash` shadowing using pure filesystem checks (no subprocess spawns).
- **Post-Compaction recovery (`PreInvocation`, AGY)**: Auto-resolves sibling compact `transcript.jsonl` when AGY passes `transcript_full.jsonl`, watches for new main-session `CHECKPOINT` steps via a `< 1 ms` raw-byte fast path (`b'"CHECKPOINT"' not in raw`, ignoring `# Browser Session Checkpoint`), and automatically re-injects `<local_env_capabilities>` once per compaction with zero Prefix Cache penalty.

## Quick Dry-Run

```powershell
'{"hookEventName":"SessionStart","cwd":"."}' | python .\modules\env-probe\session_env_probe.py --harness agy
```

Supports `--harness agy|codex|claude-code`.

---

## Planned Hardening (v0.2 Roadmap · Concept / Not Yet Implemented)

Idea notes recorded from Windows/AGY telemetry (not yet implemented or deployed):

1. **Cached Liveness Verification (Beyond `shutil.which`)**:
   - Filter out Windows 0-byte `AppExecutionAliases` (`WindowsApps`) and verify binary liveness via bounded parallel `--version` checks (`ThreadPoolExecutor`, per-tool timeout `0.8s`, total deadline `1.8s`).
   - Key the cache by `hash(PATH + [(exe_path, st_mtime_ns, st_size)...])` rather than `hash(PATH)` alone so newly installed tools invalidate immediately while hot hits stay `< 5 ms`.
   - Use `--version` strictly as a boolean liveness gate; never emit volatile version strings into prompt text.
2. **KV Prefix Cache Determinism Contract**:
   - Output must remain byte-for-byte deterministic for a given machine state: fixed `TOOL_GROUPS` order, preserved `PATH` order, LF line endings, zero timestamps or random IDs, and never assemble parallel results in `as_completed()` order.
