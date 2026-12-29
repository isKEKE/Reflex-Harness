#!/usr/bin/env python3
"""Zero-dependency Post-Compaction unblinding & Pre-Compaction runway hook.

Watches AGY `PreInvocation` calls via a <1 ms raw-byte fast path:
  1. Post-Compaction Unblinding: Activates strictly once after each main-session
     `CHECKPOINT` compaction (explicitly excluding `# Browser Session Checkpoint`
     subagent checkpoints).
  2. Pre-Compaction Runway Nudge (AGY only): Once per compaction epoch when the
     latest `PLANNER_RESPONSE` crosses 440K tokens (~86% of AGY's ~512K
     auto-compaction ceiling), emits a 1-line `metadata.user_markdown` hint
     (`systemMessage: ""` -> 0 model tokens, 0 KV Prefix Cache penalty) nudging
     a clean manual `/compact` to avoid AGY's 1-turn auto-compaction blind window.

Design principles (aligned with Reflex-Harness):
  - Zero semantic guessing: never tries to score drafts vs. locked finals or
    hardcode project layouts. Groups evicted media purely by parent directory
    topology (`dir/ (N files, latest: ...)`), capped at O(1) slots, filters
    ephemeral `browser_evidence` screenshots, scopes media counts to the
    current compaction epoch, and surfaces recently edited files plus active
    read-only `SKILL.md` / harness anchor docs so any Project Harness (e.g.,
    multimodal, SDD) naturally reconnects with its source of truth.
  - Zero network/SMB stat hazards: pure in-memory scan of compact
    `transcript.jsonl` (auto-resolving sibling compact log when AGY passes
    `transcript_full.jsonl`, with no `os.path.exists()` calls over historical
    media paths).
  - Adaptive two-track notice:
      * Track A (0 media): ~90-140 tokens, text/code compaction coordinates
        (recently edited files + active read-only skills/anchors + compact
        transcript path for `rg -n`), zero visual noise.
      * Track B (>=1 media): ~200-310 tokens, breaks multimodal false confidence
        with exact current-epoch evicted modality counts, directory-grouped media
        topology, persistent user uploads, recently edited files, active
        read-only skills/anchors, and compact transcript path.
  - Zero Prefix Cache penalty & deterministic LF output (no timestamps).

Usage (AGY PreInvocation hook):
  python compaction_unblind.py --harness agy --event PreInvocation

Offline inspection on a transcript:
  python compaction_unblind.py --inspect <path/to/transcript.jsonl> [--simulate]
"""

import argparse
import json
import os
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

NOTICE_TAG = "<compaction_unblind_notice>"
BROWSER_CKPT_MARKER = "# Browser Session Checkpoint"

MAX_MEDIA_DIRS = 6
MAX_EDITED_FILES = 5
MAX_READ_ANCHORS = 5
MAX_INLINE_NAMES = 3
MAX_INLINE_NAMES_CHARS = 72

PRE_COMPACT_WARN_TOKENS = 440_000
AUTO_COMPACT_CEILING_TOKENS = 512_000
TAIL_SCAN_BYTES = 131_072

IMAGE_EXTS = {
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp",
    ".tiff", ".tif", ".heic", ".avif",
}
VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac", ".opus"}
PDF_EXTS = {".pdf"}

ALL_MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS | AUDIO_EXTS | PDF_EXTS

# Structural harness / project SSOT anchor basenames (harness-agnostic)
ANCHOR_FILENAMES = {
    "skill.md",
    "agents.md",
    "claude.md",
    "gemini.md",
    "project.md",
    "handoff.md",
    "spec.md",
    "plan.md",
    "plan-index.md",
    "context.md",
    "project-map.md",
    "flow_assets.md",
    "pipeline_state.json",
}

READ_TOOLS = {"read_file", "view_file"}
EDIT_TOOLS = {
    "write_file",
    "write_to_file",
    "edit_file",
    "replace_file_content",
    "multi_replace_file_content",
}

NOISE_PATH_FRAGMENTS = (
    ".system_generated",
    "\\browser_evidence\\",
    ".compaction_unblind_state.json",
    ".env_probe_state.json",
    ".hook_state.json",
)


def _decode_arg_str(val: Any) -> str:
    """Unwrap AGY transcript JSON-encoded tool arg strings safely."""
    if not isinstance(val, str):
        return ""
    s = val.strip()
    if not s:
        return ""
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded.strip()
        except Exception:
            return s[1:-1].replace("\\\\", "\\").strip()
    return s


def _normalize_media_uri(uri: str) -> str:
    """Convert file:// URI or raw path into a clean normalized local path."""
    s = uri.strip()
    if not s:
        return ""
    if s.lower().startswith("file:///"):
        rest = urllib.parse.unquote(s[8:])
        # Windows drive path e.g. C:/Users/... -> C:\Users\...
        if len(rest) >= 2 and rest[1] == ":":
            s = rest
        else:
            s = "/" + rest
    elif s.lower().startswith("file://"):
        s = urllib.parse.unquote(s[7:])
    return os.path.normpath(s)


def _norm_key(path_str: str) -> str:
    return os.path.normcase(os.path.normpath(path_str))


def _classify_modality(path_str: str, mime_type: str = "") -> Optional[str]:
    mime = (mime_type or "").lower()
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/"):
        return "audio"
    if mime == "application/pdf":
        return "pdf"

    ext = os.path.splitext(path_str)[1].lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in PDF_EXTS:
        return "pdf"
    return None


def _is_noise_path(path_str: str) -> bool:
    low = path_str.lower().replace("/", "\\")
    return any(frag in low for frag in NOISE_PATH_FRAGMENTS)


def _is_read_anchor(path_str: str) -> bool:
    base = os.path.basename(path_str).lower()
    return base in ANCHOR_FILENAMES


def _resolve_compact_transcript(transcript_path: str) -> Path:
    """Prefer sibling compact `transcript.jsonl` when given `transcript_full.jsonl`."""
    p = Path(transcript_path)
    if p.name.lower() == "transcript_full.jsonl":
        compact = p.with_name("transcript.jsonl")
        try:
            if compact.is_file():
                return compact
        except OSError:
            pass
    return p


def _is_browser_checkpoint(obj: Dict[str, Any]) -> bool:
    content = str(obj.get("content") or "")
    return BROWSER_CKPT_MARKER in content


def _find_latest_main_checkpoint(
    raw: bytes,
) -> Optional[Tuple[int, int, Optional[int], List[bytes]]]:
    """Return (last_ckpt_idx, last_ckpt_step, prev_ckpt_idx, lines) for latest main CHECKPOINT.

    Fast path returns None in <1 ms when no CHECKPOINT marker exists.
    Explicitly ignores browser subagent checkpoints (`# Browser Session Checkpoint`).
    """
    if b'"CHECKPOINT"' not in raw:
        return None

    lines = raw.splitlines()
    last_ckpt_idx: Optional[int] = None
    last_ckpt_step: Optional[int] = None
    prev_ckpt_idx: Optional[int] = None

    for idx in range(len(lines) - 1, -1, -1):
        ln = lines[idx]
        if b'"CHECKPOINT"' not in ln:
            continue
        try:
            obj = json.loads(ln.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if not isinstance(obj, dict) or obj.get("type") != "CHECKPOINT":
            continue
        if _is_browser_checkpoint(obj):
            if last_ckpt_idx is None:
                return None
            continue
        if last_ckpt_idx is None:
            last_ckpt_idx = idx
            step_val = obj.get("step_index")
            last_ckpt_step = (
                step_val
                if isinstance(step_val, int) and not isinstance(step_val, bool)
                else idx
            )
        else:
            prev_ckpt_idx = idx
            break

    if last_ckpt_idx is None or last_ckpt_step is None:
        return None

    return last_ckpt_idx, last_ckpt_step, prev_ckpt_idx, lines


def _find_unrecovered_main_checkpoint(
    raw: bytes,
) -> Optional[Tuple[int, int, Optional[int], List[bytes]]]:
    """Return (line_idx, ckpt_step, prev_ckpt_idx, lines) for latest unrecovered main CHECKPOINT."""
    found = _find_latest_main_checkpoint(raw)
    if found is None:
        return None

    last_ckpt_idx, last_ckpt_step, prev_ckpt_idx, lines = found

    tag_bytes = NOTICE_TAG.encode("utf-8")
    for ln in lines[last_ckpt_idx + 1 :]:
        if tag_bytes not in ln or b'"SYSTEM_MESSAGE"' not in ln:
            continue
        try:
            obj = json.loads(ln.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if (
            isinstance(obj, dict)
            and obj.get("type") == "SYSTEM_MESSAGE"
            and NOTICE_TAG in str(obj.get("content") or "")
        ):
            return None

    return last_ckpt_idx, last_ckpt_step, prev_ckpt_idx, lines


def _extract_latest_context_tokens(raw: bytes) -> int:
    """Return input_tokens + cache_read_tokens of the latest PLANNER_RESPONSE via tail scan."""
    if b'"PLANNER_RESPONSE"' not in raw:
        return 0
    tail = raw[-TAIL_SCAN_BYTES:] if len(raw) > TAIL_SCAN_BYTES else raw
    for ln in reversed(tail.splitlines()):
        if b'"PLANNER_RESPONSE"' not in ln or b'"input_tokens"' not in ln:
            continue
        try:
            obj = json.loads(ln.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if not isinstance(obj, dict) or obj.get("type") != "PLANNER_RESPONSE":
            continue
        inp = obj.get("input_tokens")
        cache = obj.get("cache_read_tokens")
        if isinstance(inp, int) and not isinstance(inp, bool):
            c_val = cache if isinstance(cache, int) and not isinstance(cache, bool) else 0
            return inp + c_val
    return 0


def _current_epoch_id(raw: bytes) -> int:
    """Return latest main CHECKPOINT step_index, or -1 if still in Epoch 0."""
    found = _find_latest_main_checkpoint(raw)
    if found is None:
        return -1
    return found[1]


def _scan_range(
    lines: List[bytes], start_idx: int, end_idx: int
) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """Scan a slice of transcript lines for uploads, media reads, edits, and read-only anchors."""
    upload_files: Dict[str, Dict[str, Any]] = {}
    read_files: Dict[str, Dict[str, Any]] = {}
    edited_files: Dict[str, Dict[str, Any]] = {}
    read_anchors: Dict[str, Dict[str, Any]] = {}

    for raw_ln in lines[start_idx:end_idx]:
        if b'"media"' not in raw_ln and b'"tool_calls"' not in raw_ln:
            continue
        try:
            obj = json.loads(raw_ln.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue

        step_raw = obj.get("step_index")
        step = step_raw if isinstance(step_raw, int) and not isinstance(step_raw, bool) else 0
        stype = obj.get("type")

        # 1. User-uploaded media in USER_INPUT
        if stype == "USER_INPUT" and isinstance(obj.get("media"), list):
            for item in obj["media"]:
                if not isinstance(item, dict):
                    continue
                uri = str(item.get("uri") or "")
                if not uri:
                    continue
                norm_p = _normalize_media_uri(uri)
                if not norm_p or _is_noise_path(norm_p):
                    continue
                mod = _classify_modality(norm_p, str(item.get("mime_type") or "")) or "media"
                k = _norm_key(norm_p)
                prev = upload_files.get(k)
                if prev is None:
                    upload_files[k] = {
                        "path": norm_p,
                        "modality": mod,
                        "last_step": step,
                        "count": 1,
                    }
                else:
                    prev["path"] = norm_p
                    prev["last_step"] = max(prev["last_step"], step)
                    prev["count"] += 1

        # 2. Tool calls (read_file/view_file for media + anchors; write_file/edit_file for docs/code)
        tool_calls = obj.get("tool_calls")
        if not isinstance(tool_calls, list):
            continue
        for tc in tool_calls:
            if not isinstance(tc, dict):
                continue
            tname = str(tc.get("name") or "")
            args = tc.get("args")
            if not isinstance(args, dict):
                continue

            if tname in READ_TOOLS:
                raw_path = (
                    _decode_arg_str(args.get("Path"))
                    or _decode_arg_str(args.get("AbsolutePath"))
                    or _decode_arg_str(args.get("file_path"))
                )
                if not raw_path:
                    continue
                norm_p = os.path.normpath(raw_path)
                if _is_noise_path(norm_p):
                    continue
                mod = _classify_modality(norm_p)
                if mod is not None:
                    k = _norm_key(norm_p)
                    prev = read_files.get(k)
                    if prev is None:
                        read_files[k] = {
                            "path": norm_p,
                            "modality": mod,
                            "last_step": step,
                            "count": 1,
                        }
                    else:
                        prev["path"] = norm_p
                        prev["last_step"] = max(prev["last_step"], step)
                        prev["count"] += 1
                elif _is_read_anchor(norm_p):
                    k = _norm_key(norm_p)
                    prev = read_anchors.get(k)
                    if prev is None:
                        read_anchors[k] = {
                            "path": norm_p,
                            "last_step": step,
                            "count": 1,
                        }
                    else:
                        prev["path"] = norm_p
                        prev["last_step"] = max(prev["last_step"], step)
                        prev["count"] += 1

            elif tname in EDIT_TOOLS:
                raw_path = (
                    _decode_arg_str(args.get("Path"))
                    or _decode_arg_str(args.get("TargetFile"))
                    or _decode_arg_str(args.get("file_path"))
                )
                if not raw_path:
                    continue
                norm_p = os.path.normpath(raw_path)
                if _is_noise_path(norm_p):
                    continue
                k = _norm_key(norm_p)
                prev = edited_files.get(k)
                if prev is None:
                    edited_files[k] = {
                        "path": norm_p,
                        "last_step": step,
                        "count": 1,
                    }
                else:
                    prev["path"] = norm_p
                    prev["last_step"] = max(prev["last_step"], step)
                    prev["count"] += 1

    return {
        "upload_files": upload_files,
        "read_files": read_files,
        "edited_files": edited_files,
        "read_anchors": read_anchors,
    }


def _merge_with_backfill(
    primary: Dict[str, Dict[str, Any]],
    earlier: Dict[str, Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """Merge current-epoch entries with earlier-epoch entries (preserving latest step & total count)."""
    merged: Dict[str, Dict[str, Any]] = {}
    for k, v in earlier.items():
        merged[k] = dict(v)
    for k, v in primary.items():
        if k in merged:
            merged[k]["path"] = v["path"]
            merged[k]["last_step"] = max(merged[k]["last_step"], v["last_step"])
            merged[k]["count"] += v["count"]
        else:
            merged[k] = dict(v)
    return merged


def _extract_facts(
    lines: List[bytes],
    end_idx: int,
    epoch_start_idx: int = 0,
) -> Dict[str, Any]:
    """Extract zero-semantics factual coordinates from pre-compaction transcript lines.

    Media reads are strictly scoped to the current compaction epoch
    (`epoch_start_idx..end_idx`) so completed projects from earlier compactions
    never inflate counts or crowd out current directory slots. User uploads,
    edited files, and read-only skills/anchors prioritize the current epoch while
    preserving continuity across epochs when needed.
    """
    epoch_facts = _scan_range(lines, epoch_start_idx, end_idx)
    if epoch_start_idx > 0:
        earlier_facts = _scan_range(lines, 0, epoch_start_idx)
    else:
        earlier_facts = {
            "upload_files": {},
            "read_files": {},
            "edited_files": {},
            "read_anchors": {},
        }

    # User-uploaded reference media persists across epochs; dedupe against current-epoch reads
    upload_files = _merge_with_backfill(
        epoch_facts["upload_files"], earlier_facts["upload_files"]
    )
    read_files = dict(epoch_facts["read_files"])

    for uk in upload_files:
        if uk in read_files:
            upload_files[uk]["last_step"] = max(
                upload_files[uk]["last_step"], read_files[uk]["last_step"]
            )
            del read_files[uk]

    # Edited files: current epoch preferred, backfilled from earlier epochs if < MAX_EDITED_FILES
    if len(epoch_facts["edited_files"]) >= MAX_EDITED_FILES or not earlier_facts["edited_files"]:
        edited_files = dict(epoch_facts["edited_files"])
    else:
        edited_files = _merge_with_backfill(
            epoch_facts["edited_files"], earlier_facts["edited_files"]
        )

    # Read-only skills/anchors: merge across session sorted by recency (capped at MAX_READ_ANCHORS)
    read_anchors = _merge_with_backfill(
        epoch_facts["read_anchors"], earlier_facts["read_anchors"]
    )

    return {
        "upload_files": upload_files,
        "epoch_uploads": epoch_facts["upload_files"],
        "read_files": read_files,
        "edited_files": edited_files,
        "read_anchors": read_anchors,
        "is_multi_epoch": epoch_start_idx > 0,
    }


def _group_by_directory(
    files_map: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Group media entries strictly by parent directory (zero semantic scoring)."""
    groups: Dict[str, Dict[str, Any]] = {}
    for entry in files_map.values():
        fp = entry["path"]
        parent = os.path.dirname(fp)
        fname = os.path.basename(fp)
        dkey = _norm_key(parent)
        step = entry["last_step"]
        g = groups.get(dkey)
        if g is None:
            groups[dkey] = {
                "dir": parent,
                "dkey": dkey,
                "last_step": step,
                "files": [(step, fname, fp)],
            }
        else:
            g["last_step"] = max(g["last_step"], step)
            g["files"].append((step, fname, fp))

    result: List[Dict[str, Any]] = []
    for g in groups.values():
        # Deterministic ordering inside each directory: newest step first, then filename
        g["files"].sort(key=lambda it: (-it[0], it[1].lower()))
        result.append(g)

    # Deterministic directory ordering: most recently touched first, tie-break by dir key
    result.sort(key=lambda g: (-g["last_step"], g["dkey"]))
    return result


def _format_dir_entry(group: Dict[str, Any]) -> str:
    files = group["files"]
    count = len(files)
    latest_step, latest_name, latest_full = files[0]
    sep = "\\" if "\\" in group["dir"] else "/"
    dir_disp = group["dir"].rstrip("\\/") + sep

    if count == 1:
        return f"  - {latest_full} (step {latest_step})"

    if count <= MAX_INLINE_NAMES:
        joined = ", ".join(it[1] for it in files)
        if len(joined) <= MAX_INLINE_NAMES_CHARS:
            return f"  - {dir_disp} ({count} files, step {latest_step}: {joined})"

    return f"  - {dir_disp} ({count} files, step {latest_step}, latest: {latest_name})"


def _format_modality_summary(
    upload_files: Dict[str, Dict[str, Any]],
    read_files: Dict[str, Dict[str, Any]],
) -> str:
    counts: Dict[str, int] = {"image": 0, "video": 0, "audio": 0, "pdf": 0}
    for entry in read_files.values():
        m = entry.get("modality")
        if m in counts:
            counts[m] += 1

    parts: List[str] = []
    labels = [
        ("image", "image", "images"),
        ("video", "video", "videos"),
        ("audio", "audio file", "audio files"),
        ("pdf", "PDF", "PDFs"),
    ]
    for key, singular, plural in labels:
        n = counts[key]
        if n > 0:
            parts.append(f"{n} {singular if n == 1 else plural}")

    nu = len(upload_files)
    if nu > 0:
        parts.append(f"{nu} {'user upload' if nu == 1 else 'user uploads'}")

    return ", ".join(parts) if parts else "media files"


def _state_file_path(data: Dict[str, Any]) -> Path:
    art_dir = str(data.get("artifactDirectoryPath") or "").strip()
    if art_dir:
        return Path(art_dir) / "scratch" / ".compaction_unblind_state.json"
    return Path(tempfile.gettempdir()) / "reflex-harness-compaction-unblind-state.json"


def _load_state(path: Path) -> Dict[str, Any]:
    try:
        if path.is_file():
            obj = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                return obj
    except Exception:
        pass
    return {}


def _save_state(path: Path, state: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if len(state) > 200:
            keys = list(state.keys())[-200:]
            state = {k: state[k] for k in keys}
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _build_notice(
    ckpt_step: int,
    transcript_path: str,
    facts: Dict[str, Any],
) -> Tuple[str, str]:
    """Build deterministic adaptive notice and return (track_name, notice_text)."""
    upload_files = facts["upload_files"]
    read_files = facts["read_files"]
    edited_files = facts["edited_files"]
    read_anchors = facts.get("read_anchors") or {}
    is_multi_epoch = bool(facts.get("is_multi_epoch"))

    total_media = len(upload_files) + len(read_files)

    sorted_edits = sorted(
        edited_files.values(),
        key=lambda e: (-e["last_step"], _norm_key(e["path"])),
    )[:MAX_EDITED_FILES]
    shown_edit_keys = {_norm_key(e["path"]) for e in sorted_edits}

    sorted_anchors = sorted(
        (a for k, a in read_anchors.items() if k not in shown_edit_keys),
        key=lambda a: (-a["last_step"], _norm_key(a["path"])),
    )[:MAX_READ_ANCHORS]

    if total_media == 0:
        lines: List[str] = [
            NOTICE_TAG,
            f"Context compaction occurred at step {ckpt_step}. Earlier tool outputs, exact errors, and verbatim quotes were folded into a lossy summary.",
            "Do not guess exact lines or error messages from summary memory; query the local log with `rg -n` when exact details matter:",
            f"- Transcript: {transcript_path}",
        ]
        if sorted_edits:
            lines.append(f"- Recently edited files (latest {len(sorted_edits)}):")
            for e in sorted_edits:
                cnt_note = f"{e['count']}x, " if e["count"] > 1 else ""
                lines.append(f"  - {e['path']} ({cnt_note}step {e['last_step']})")
        if sorted_anchors:
            lines.append(f"- Active read-only skills/anchors (latest {len(sorted_anchors)}):")
            for a in sorted_anchors:
                lines.append(f"  - {a['path']} (step {a['last_step']})")
        lines.append("</compaction_unblind_notice>")
        return "TEXT_ONLY", "\n".join(lines)

    epoch_uploads = facts.get("epoch_uploads") or {}
    has_epoch_media = bool(read_files or epoch_uploads)
    if is_multi_epoch and has_epoch_media:
        mod_summary = _format_modality_summary(epoch_uploads, read_files)
        scope_note = "in this epoch "
    else:
        mod_summary = _format_modality_summary(upload_files, read_files)
        scope_note = ""

    upload_groups = _group_by_directory(upload_files)
    read_groups = _group_by_directory(read_files)

    lines = [
        NOTICE_TAG,
        f"Context compaction occurred at step {ckpt_step}. Previously viewed media {scope_note}({mod_summary}) and exact tool outputs before this checkpoint were evicted from your active window. The checkpoint summary is lossy text -- do NOT assume you still remember visual, video, or audio details from memory.",
        "",
        "Evicted session coordinates (re-read only what the current task actually needs):",
    ]

    if upload_groups:
        if is_multi_epoch and len(epoch_uploads) != len(upload_files):
            lines.append(
                f"- User uploads ({len(upload_files)} session total, {len(epoch_uploads)} this epoch):"
            )
        else:
            lines.append(f"- User uploads ({len(upload_files)} total):")
        for ug in upload_groups[:2]:
            lines.append(_format_dir_entry(ug))

    if read_groups:
        shown = read_groups[:MAX_MEDIA_DIRS]
        header_note = (
            f"latest {len(shown)} of {len(read_groups)} dirs"
            if len(read_groups) > MAX_MEDIA_DIRS
            else f"{len(read_groups)} {'dir' if len(read_groups) == 1 else 'dirs'}"
        )
        lines.append(f"- Media directories read ({header_note}):")
        for rg in shown:
            lines.append(_format_dir_entry(rg))

    if sorted_edits:
        lines.append(f"- Recently edited docs/files (latest {len(sorted_edits)}):")
        for e in sorted_edits:
            cnt_note = f"{e['count']}x, " if e["count"] > 1 else ""
            lines.append(f"  - {e['path']} ({cnt_note}step {e['last_step']})")

    if sorted_anchors:
        lines.append(f"- Active read-only skills/anchors (latest {len(sorted_anchors)}):")
        for a in sorted_anchors:
            lines.append(f"  - {a['path']} (step {a['last_step']})")

    lines.append(f"- Full pre-compaction log (`rg -n` for verbatim history): {transcript_path}")
    lines.append("</compaction_unblind_notice>")
    return "MULTIMODAL", "\n".join(lines)


def inspect_transcript(
    transcript_path: str, simulate: bool = False
) -> Dict[str, Any]:
    """Offline diagnostic helper for evaluating notice quality, runway nudge, and latency."""
    t0 = time.perf_counter()
    p = _resolve_compact_transcript(transcript_path)
    raw = p.read_bytes()
    t_read = (time.perf_counter() - t0) * 1000.0
    latest_tokens = _extract_latest_context_tokens(raw)
    pre_compact_nudge = latest_tokens >= PRE_COMPACT_WARN_TOKENS

    if simulate:
        lines = raw.splitlines()
        latest_ckpt = _find_latest_main_checkpoint(raw)
        epoch_start_idx = (latest_ckpt[0] + 1) if latest_ckpt is not None else 0
        ckpt_idx = len(lines)
        ckpt_step = len(lines)
    else:
        found = _find_unrecovered_main_checkpoint(raw)
        if found is None:
            t_total = (time.perf_counter() - t0) * 1000.0
            reason = "NO_CHECKPOINT"
            if b'"CHECKPOINT"' in raw:
                if BROWSER_CKPT_MARKER.encode("utf-8") in raw:
                    reason = "SKIPPED_BROWSER_CHECKPOINT"
                else:
                    reason = "ALREADY_RECOVERED_OR_NONE"
            return {
                "triggered": False,
                "reason": reason,
                "latest_tokens": latest_tokens,
                "pre_compact_nudge": pre_compact_nudge,
                "read_ms": round(t_read, 2),
                "total_ms": round(t_total, 2),
            }
        ckpt_idx, ckpt_step, prev_ckpt_idx, lines = found
        epoch_start_idx = (prev_ckpt_idx + 1) if prev_ckpt_idx is not None else 0

    facts = _extract_facts(lines, ckpt_idx, epoch_start_idx=epoch_start_idx)
    track, notice = _build_notice(ckpt_step, str(p), facts)
    t_total = (time.perf_counter() - t0) * 1000.0

    return {
        "triggered": True,
        "track": track,
        "ckpt_step": ckpt_step,
        "latest_tokens": latest_tokens,
        "pre_compact_nudge": pre_compact_nudge,
        "read_ms": round(t_read, 2),
        "total_ms": round(t_total, 2),
        "chars": len(notice),
        "approx_tokens": max(1, round(len(notice) / 3.8)),
        "upload_count": len(facts["upload_files"]),
        "read_media_count": len(facts["read_files"]),
        "edited_count": len(facts["edited_files"]),
        "anchor_count": len(facts["read_anchors"]),
        "notice": notice,
    }


def _format_output(harness: str, event: str, text: str) -> Dict[str, Any]:
    if harness == "agy":
        return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
    return {
        "hookSpecificOutput": {
            "hookEventName": event or "PreInvocation",
            "additionalContext": text,
        }
    }


def _format_pre_compact_nudge(tokens: int) -> Dict[str, Any]:
    """Build a zero-model-token AGY inline UI nudge via `metadata.user_markdown`."""
    tok_k = round(tokens / 1000)
    pct = min(99, round(tokens / AUTO_COMPACT_CEILING_TOKENS * 100))
    md = (
        f"> **Compaction Runway** · Context reached ~{tok_k}K / 512K ({pct}%). "
        "Run `/compact` before the next major phase to avoid AGY's 1-turn auto-compaction blind window."
    )
    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": "",
                    "metadata": {"user_markdown": md},
                }
            }
        ]
    }


def _has_structured_user_input(raw: bytes) -> bool:
    """Return True iff raw transcript JSONL contains a top-level USER_INPUT record."""
    if b'"USER_INPUT"' not in raw:
        return False
    for ln in raw.splitlines():
        if b'"USER_INPUT"' not in ln:
            continue
        try:
            obj = json.loads(ln.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get("type") == "USER_INPUT":
            return True
    return False


def _maybe_pre_compact_nudge(
    harness: str,
    data: Dict[str, Any],
    raw: bytes,
    conv_id: str,
    st_path: Path,
    epoch_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Emit a once-per-epoch zero-token UI nudge when approaching the 512K cliff."""
    if harness != "agy":
        return {}
    if not str(data.get("lastUserInput") or "").strip():
        return {}
    if not _has_structured_user_input(raw):
        return {}

    latest_tokens = _extract_latest_context_tokens(raw)
    if latest_tokens < PRE_COMPACT_WARN_TOKENS:
        return {}

    if epoch_id is None:
        epoch_id = _current_epoch_id(raw)
    warn_key = f"warn:{conv_id}"
    state = _load_state(st_path)
    if state.get(warn_key) == epoch_id:
        return {}

    state[warn_key] = epoch_id
    _save_state(st_path, state)
    return _format_pre_compact_nudge(latest_tokens)


def _run_hook(harness: str, event: str, data: Dict[str, Any]) -> Dict[str, Any]:
    if event and event != "PreInvocation":
        return {}

    transcript_path = str(
        data.get("transcriptPath") or data.get("transcript_path") or ""
    ).strip()
    if not transcript_path:
        return {}

    p = _resolve_compact_transcript(transcript_path)
    if not p.is_file():
        return {}

    try:
        raw = p.read_bytes()
    except OSError:
        return {}

    conv_id = str(data.get("conversationId") or data.get("sessionId") or "default")
    st_path = _state_file_path(data)

    latest = _find_latest_main_checkpoint(raw)
    if latest is None:
        return _maybe_pre_compact_nudge(harness, data, raw, conv_id, st_path, epoch_id=-1)

    ckpt_idx, ckpt_step, prev_ckpt_idx, lines = latest

    # Check whether this checkpoint was already recovered in transcript or state
    tag_bytes = NOTICE_TAG.encode("utf-8")
    for ln in lines[ckpt_idx + 1 :]:
        if tag_bytes not in ln or b'"SYSTEM_MESSAGE"' not in ln:
            continue
        try:
            obj = json.loads(ln.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if (
            isinstance(obj, dict)
            and obj.get("type") == "SYSTEM_MESSAGE"
            and NOTICE_TAG in str(obj.get("content") or "")
        ):
            return _maybe_pre_compact_nudge(
                harness, data, raw, conv_id, st_path, epoch_id=ckpt_step
            )

    state = _load_state(st_path)
    prev_step = state.get(conv_id)
    if isinstance(prev_step, int) and not isinstance(prev_step, bool) and prev_step >= ckpt_step:
        return _maybe_pre_compact_nudge(
            harness, data, raw, conv_id, st_path, epoch_id=ckpt_step
        )

    epoch_start_idx = (prev_ckpt_idx + 1) if prev_ckpt_idx is not None else 0
    facts = _extract_facts(lines, ckpt_idx, epoch_start_idx=epoch_start_idx)
    _track, notice = _build_notice(ckpt_step, str(p), facts)

    state[conv_id] = ckpt_step
    _save_state(st_path, state)
    return _format_output(harness, event, notice)


def main() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--harness", default="agy", choices=["agy", "codex", "claude-code"])
    parser.add_argument("--event", default="", help="Lifecycle event: PreInvocation")
    parser.add_argument("--inspect", default="", help="Offline inspect a transcript.jsonl file")
    parser.add_argument(
        "--simulate",
        action="store_true",
        help="With --inspect, simulate compaction at EOF even if no CHECKPOINT exists yet",
    )
    args, _ = parser.parse_known_args()

    if args.inspect:
        res = inspect_transcript(args.inspect, simulate=args.simulate)
        if not res.get("triggered"):
            nudge_note = (
                f" | pre_compact_nudge=YES ({res.get('latest_tokens'):,} tok)"
                if res.get("pre_compact_nudge")
                else f" | latest_tokens={res.get('latest_tokens'):,}"
            )
            print(
                f"SKIP ({res.get('reason')}) | read={res.get('read_ms')}ms | total={res.get('total_ms')}ms{nudge_note}"
            )
            return
        print(
            f"TRIGGER [{res['track']}] step={res['ckpt_step']} | "
            f"read={res['read_ms']}ms total={res['total_ms']}ms | "
            f"~{res['approx_tokens']} tok ({res['chars']} chars) | "
            f"uploads={res['upload_count']} read_media={res['read_media_count']} "
            f"edits={res['edited_count']} anchors={res['anchor_count']}"
        )
        print(res["notice"])
        return

    try:
        raw_in = sys.stdin.read()
        data: Dict[str, Any] = json.loads(raw_in) if raw_in.strip() else {}
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}

    event = str(args.event or data.get("hookEventName") or "PreInvocation")

    try:
        out = _run_hook(args.harness, event, data)
    except Exception:
        out = {}

    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
