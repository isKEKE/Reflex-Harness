# Module: `env-probe` (Live Environment Unblinding)

> **Topic**: [Topic 001 · SessionStart Capability Unblinding](../../topics/001-env-probe/REPORT.md) ([简体中文](../../topics/001-env-probe/REPORT.zh-CN.md))  
> **Hook Events**: `SessionStart`, `PreInvocation` (AGY post-compaction recovery)  
> **Dependencies**: Python 3.10+ stdlib only

## What It Does

`session_env_probe.py` injects a compact, strictly factual, byte-for-byte deterministic snapshot of the local toolchain at session startup so strong models can organically adopt faster CLIs and avoid shell/PATH traps without rigid behavioral mandates:

- **Live `SessionStart` PATH snapshot**: Scans `PATH` for curated non-interactive friction reducers & safety brakes (`rg`, `fd`, `jq`, `sqlite3`, `7z`, `ffmpeg`, `ffprobe`, `gitleaks`, `uv`, `pytest`, `git`, `node`, `bun`, `cargo`, etc.), workspace `.venv`, Windows MSYS2/MinGW Python PATH shadowing, and Git Bash vs. WSL `bash` shadowing using pure filesystem checks (no subprocess spawns).
- **Windows 0-byte `WindowsApps` Alias Filtering**: Detects and skips 0-byte Windows `AppExecutionAliases` under `WindowsApps` (`python.exe`, `bash.exe`, or shadowed CLI stubs) in both single-tool resolution (`_which_real`) and multi-hit PATH scans (`_find_all_on_path`), falling through cleanly to real binaries later on `PATH`.
- **Non-PATH Tool De-Blinding (`L0 Push` + `L1 Pull`)**:
  - **L0 Push (minimal curated whitelist, capped at 6 items)**: Dynamically discovers verified headless/CLI-drivable tools installed outside `PATH` (e.g., `blender`, `tesseract`, `drawio`, `autohotkey`, `pandoc`, `graphviz`, `cmake`, `adb`, `scrcpy`, `ollama`) across standard OS roots, dynamic sibling roots, optional `ENV_PROBE_SCAN_ROOTS` / `env_probe_config.json`, and Windows Registry `App Paths`, deduplicating anything already on `PATH`.
  - **L1 Pull (0 permanent tokens, on-demand inventory)**: Lazily caches a deterministic local software inventory JSON (`$XDG_CACHE_HOME/reflex-harness/tool_inventory.json`, overridable via `ENV_PROBE_INVENTORY_PATH`, 24h TTL) and injects only a 1-line pointer so agents read the broader catalog strictly on demand.
  - **Explicit Exclusion Fence (`FORBIDDEN_TOOLS`)**: Hard-blocks Everything CLI (`es.exe`), detour/rewrite tools (`yt-dlp`, `markitdown`, `ast-grep`/`sg`, `magick`, `duckdb`, `yq`), shell overrides (`pwsh`), human TUIs (`lazygit`, `fzf`, `bat`, `eza`, `delta`, `zoxide`), and host-conflicting/destructive infra (`rclone`, `agent-browser`) from both PATH and non-PATH L0 Push.
- **Post-Compaction recovery (`PreInvocation`, AGY)**: Auto-resolves sibling compact `transcript.jsonl` when AGY passes `transcript_full.jsonl`, watches for new main-session `CHECKPOINT` steps via a `< 1 ms` raw-byte fast path (`b'"CHECKPOINT"' not in raw`, ignoring `# Browser Session Checkpoint`), and automatically re-injects `<local_env_capabilities>` once per compaction with zero Prefix Cache penalty.

## Quick Dry-Run & Inspection

```powershell
# Inspect rendered capability block and estimated token count
python .\modules\env-probe\session_env_probe.py --harness agy --inspect

# Force refresh the L1 Pull software inventory JSON
python .\modules\env-probe\session_env_probe.py --harness agy --refresh-inventory

# Hook stdin dry-run
'{"hookEventName":"SessionStart","cwd":"."}' | python .\modules\env-probe\session_env_probe.py --harness agy
```

Supports `--harness agy|codex|claude-code`.

---

## KV Prefix Cache Determinism & Future Notes

- **Determinism Contract (Implemented)**: Fixed `TOOL_GROUPS` and `NON_PATH_L0_WHITELIST` ordering, preserved `PATH` resolution order, sorted directory scans, LF-only line endings, and zero volatile timestamps or version strings in prompt text.
- **Optional Future Idea (Deferred)**: Cached subprocess `--version` liveness probes remain deliberately deferred because pure filesystem + WindowsApps 0-byte alias filtering achieves high accuracy with zero subprocess overhead.
