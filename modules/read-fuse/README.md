# Module: `read-fuse` (Tiered Physical Read Circuit Breaker)

> **Topic**: [Topic 002 · Tiered Physical Read Fuse](../../topics/002-read-fuse/README.md)  
> **Hook Events**: `PostToolUse` (`matcher: "read_file|view_file"`)  
> **Dependencies**: Python 3.10+ stdlib only

## What It Does

`read_fuse.py` enforces file-type-aware physical bounds silently via `PostToolUse.overwriteResult` while leaving normal source code, binary/media reads, and targeted slices 100% untouched:

1. **Track A — Logs, Streaming Data, Lockfiles & Minified Assets (Structural Log Profile)**:
   - `.log`, `.jsonl`, `.ndjson`, `.csv`, `.tsv`, `.out`, `.err` **> 20 KB**
   - `.json`, `.txt`, `*.lock`, `*.min.js`, `*.min.css`, `*.map` **> 40 KB**
   - Fires on bare full reads **and** on wide log slices (`> 250 lines` and `> threshold`). Targeted slices (`<= 250 lines`) pass through verbatim.
   - Replaces raw output with a ~5 KB **Structural Log Profile** (timeline anchors, message templates & field samples, error/warn index, head 10 / tail 20 lines, and `rg`/Python filtering guidance). Uses head/tail seek for files `> 10 MB`.
2. **Track B — Regular Source Code & Docs (100% Pass-Through)**:
   - Any source file or doc (`<= 800 lines` and `<= 44 KB`) returns `{}` with zero interference.
3. **Track C — Monolith Source / Giant Docs Overflow (> 800 lines or > 44 KB)**:
   - Fires **only** when no `StartLine` / `EndLine` / `ByteOffset` is provided. Replaces blind mid-file truncation with a zero-dependency structural outline (Python `ast` / regex / Markdown heading tree with exact `Lstart-Lend` ranges) plus top 30 lines. Any ranged source read passes through untouched.
4. **Hard Pass-Through Guarantees**:
   - Binary/media files (`.mp4`, `.png`, `.wav`, `.pdf`, etc.), failed tool calls, and targeted log slices (`<= 250 lines`) always pass through (`{}`).

## Quick CLI Inspection

```powershell
python .\modules\read-fuse\read_fuse.py --inspect path\to\file.log --start 1 --end 800
```
