#!/usr/bin/env python3
"""Zero-dependency PostToolUse adaptive read fuse for Coding Agent Harnesses.

Applies a tiered, file-type-aware strategy on `read_file`:

  - Track A (Logs, streaming data, lockfiles, minified assets):
      Low threshold (>20 KB for .log/.jsonl/.csv/.tsv/.out/.err; >40 KB for
      .json/.txt/lockfiles/minified bundles). Fires on bare full reads AND on
      wide log slices (>250 lines and >threshold, e.g. StartLine=1..EndLine=800).
      Targeted slices (<=250 lines) always pass through verbatim.
      Replaces output silently via `overwriteResult` with a Structural Log
      Profile: timeline anchors (line <-> timestamp), message template frequency
      with schema sample lines, head/tail, and error/warn index.
  - Track B (Regular source code & docs within native ceiling: <=800 lines and <=44 KB):
      100% pass-through (`{}`). Never micromanages normal code or rule reading.
  - Track C (Monolith source / giant docs exceeding >800 lines or >44 KB):
      Only fires when NO StartLine/EndLine/ByteOffset is given. Replaces native
      mid-file truncation with a zero-dependency structural outline (Python
      stdlib AST / regex / Markdown heading tree with exact line ranges).

Explicitly ranged source/doc calls, targeted log slices (<=250 lines),
binary/media files, and errored tool calls always pass through untouched (`{}`).

Usage (AGY PostToolUse hook):
  python read_fuse.py --harness agy

Self-test on a local file:
  python read_fuse.py --inspect <path> [--start N] [--end M]
"""

import argparse
import ast
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Thresholds
LOG_DATA_MAX_BYTES = 20 * 1024         # 20 KB for raw logs / tabular / jsonl streams
BULKY_DATA_MAX_BYTES = 40 * 1024       # 40 KB for raw json / txt / lockfiles / minified
LOG_SLICE_MAX_LINES = 250              # Targeted log slices <=250 lines always pass through
SOURCE_MAX_LINES = 800                 # Matches AGY native read_file ceiling
SOURCE_MAX_BYTES = 44 * 1024           # Slightly under AGY 46,080 B truncation ceiling
FULL_SCAN_CAP_BYTES = 10 * 1024 * 1024 # 10 MB: switch to head/tail seek above this

# Preview & outline budgets
LOG_HEAD_LINES = 10
LOG_TAIL_LINES = 20
LOG_MAX_ERROR_HITS = 12
LOG_MAX_TEMPLATES = 15
LOG_TIMELINE_POINTS = 8
SOURCE_TOP_LINES = 30
MAX_OUTLINE_ITEMS = 120
MAX_LINE_CHARS = 180

LOG_DATA_EXTS = {".log", ".jsonl", ".ndjson", ".csv", ".tsv", ".out", ".err"}
BULKY_DATA_EXTS = {".json", ".txt", ".lock", ".map"}
LOCKFILE_NAMES = {
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "cargo.lock",
    "uv.lock",
    "poetry.lock",
    "composer.lock",
    "gemfile.lock",
    "pipfile.lock",
    "flake.lock",
}
BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tiff", ".tif",
    ".heic", ".avif", ".svgz",
    ".mp4", ".mov", ".webm", ".mkv", ".avi", ".flv", ".m4v",
    ".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac", ".opus", ".wma",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar", ".whl", ".jar", ".war",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".o", ".obj", ".pyc", ".pyo",
    ".class", ".wasm",
    ".db", ".sqlite", ".sqlite3", ".parquet", ".arrow", ".feather", ".npy",
    ".npz", ".pt", ".pth", ".safetensors", ".onnx", ".gguf", ".ckpt",
    ".ttf", ".otf", ".woff", ".woff2", ".eot", ".fig", ".psd", ".ai", ".sketch",
}

ERROR_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("ERROR", re.compile(r"\b(?:ERROR|ERR|FATAL|CRITICAL|PANIC)\b", re.IGNORECASE)),
    ("TRACEBACK", re.compile(r"(?:Traceback \(most recent call last\)|Exception:|Error:)", re.IGNORECASE)),
    ("WARN", re.compile(r"\b(?:WARN|WARNING)\b", re.IGNORECASE)),
]

# Timestamp patterns for timeline anchors and prefix stripping
TS_PREFIX_RE = re.compile(
    r"^\s*(?:\[)?"
    r"(?:"
    r"(?:\d{4}[-/]\d{2}[-/]\d{2}[T\s])?(\d{2}:\d{2}:\d{2})(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?"
    r"|(\d+\.\d{2}\.\d{3})(?:\.\d{3})?"
    r")"
    r"(?:\])?\s*"
)
DYNAMIC_TOKEN_RE = re.compile(
    r"^(?:"
    r"-?\d+(?:\.\d+)?(?:ms|us|ns|s|m|h|%|kb|mb|gb|b)?[,]?"
    r"|0x[0-9a-fA-F]+"
    r"|[0-9a-fA-F]{8}-[0-9a-fA-F-]{27}"
    r"|https?://\S+"
    r"|'[^']*'|\"[^\"]*\""
    r"|\{.*|\(.*|\[[\d.,\s-]+\]"
    r")$",
    re.IGNORECASE,
)

# Lightweight regex symbol extractors for non-Python monolith source files
SYMBOL_PATTERNS: Dict[str, List[re.Pattern]] = {
    "js_ts": [
        re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+[A-Za-z0-9_$]+"),
        re.compile(r"^\s*(?:export\s+)?(?:interface|type|enum)\s+[A-Za-z0-9_$]+"),
        re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s+[A-Za-z0-9_$]+\s*\("),
        re.compile(r"^\s*(?:export\s+)?const\s+[A-Za-z0-9_$]+\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z0-9_$]+)\s*=>"),
    ],
    "rust": [
        re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+[A-Za-z0-9_]+"),
        re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait|mod|type)\s+[A-Za-z0-9_]+"),
        re.compile(r"^\s*(?:unsafe\s+)?impl(?:<[^>]*>)?\s+[A-Za-z0-9_:<>,\s]+"),
    ],
    "go": [
        re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?[A-Za-z0-9_]+\s*\("),
        re.compile(r"^\s*type\s+[A-Za-z0-9_]+\s+(?:struct|interface)\b"),
    ],
    "c_like": [
        re.compile(r"^\s*(?:public|private|protected|internal|static|final|abstract|export|virtual|\s)*(?:class|interface|enum|struct|record|namespace)\s+[A-Za-z0-9_]+"),
        re.compile(r"^\s*(?:public|private|protected|internal|static|async|virtual|override|final|\s)+[A-Za-z0-9_<>\[\],\s]+\s+[A-Za-z0-9_]+\s*\([^;]*\)\s*(?:\{|where|$)"),
    ],
    "py_fallback": [
        re.compile(r"^\s*(?:async\s+)?def\s+[A-Za-z0-9_]+\s*\("),
        re.compile(r"^\s*class\s+[A-Za-z0-9_]+"),
    ],
}

EXT_TO_FAMILY: Dict[str, str] = {
    ".ts": "js_ts", ".tsx": "js_ts", ".js": "js_ts", ".jsx": "js_ts",
    ".mjs": "js_ts", ".cjs": "js_ts", ".mts": "js_ts", ".cts": "js_ts",
    ".rs": "rust",
    ".go": "go",
    ".java": "c_like", ".kt": "c_like", ".cs": "c_like",
    ".c": "c_like", ".h": "c_like", ".cc": "c_like", ".cpp": "c_like", ".hpp": "c_like",
    ".swift": "c_like", ".php": "c_like",
}


def _clip(line: str, limit: int = MAX_LINE_CHARS) -> str:
    s = line.rstrip("\r\n")
    if len(s) <= limit:
        return s
    return f"{s[:limit]} ... [+{len(s) - limit} chars]"


def _fmt_size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.2f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


def _is_binary_sample(sample: bytes) -> bool:
    if not sample:
        return False
    if sample.startswith((b"\xff\xfe", b"\xfe\xff")):
        return False
    return b"\x00" in sample


def _classify_track(path: Path) -> str:
    name_l = path.name.lower()
    ext = path.suffix.lower()
    if ext in BINARY_EXTS:
        return "binary"
    if ext in LOG_DATA_EXTS:
        return "log_data"
    if name_l in LOCKFILE_NAMES or name_l.endswith((".min.js", ".min.css")) or ext in BULKY_DATA_EXTS:
        return "bulky_data"
    return "source_doc"


def _positive_int(lower_args: Dict[str, Any], keys: Tuple[str, ...]) -> Optional[int]:
    for key in keys:
        val = lower_args.get(key)
        if val is None or val == "" or isinstance(val, bool):
            continue
        try:
            iv = int(val)
            if iv > 0:
                return iv
        except (TypeError, ValueError):
            continue
    return None


def _extract_args(
    payload: Dict[str, Any],
) -> Tuple[Optional[str], Optional[int], Optional[int], Optional[int]]:
    """Return (resolved_path, start_line, end_line, byte_offset)."""
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return None, None, None, None
    args = tool_call.get("args")
    if not isinstance(args, dict):
        return None, None, None, None

    lower_args = {str(k).lower(): v for k, v in args.items()}

    raw_path: Optional[str] = None
    for key in ("path", "absolutepath", "file_path", "filepath"):
        val = lower_args.get(key)
        if isinstance(val, str) and val.strip():
            raw_path = val.strip()
            break

    start_line = _positive_int(lower_args, ("startline", "start_line", "offset"))
    end_line = _positive_int(lower_args, ("endline", "end_line"))
    limit = _positive_int(lower_args, ("limit",))
    if end_line is None and limit is not None:
        end_line = (start_line or 1) + limit - 1
    byte_offset = _positive_int(lower_args, ("byteoffset", "byte_offset"))

    if not raw_path:
        return None, start_line, end_line, byte_offset

    p = Path(raw_path)
    if not p.is_absolute():
        cwd = payload.get("cwd")
        if isinstance(cwd, str) and cwd.strip():
            p = Path(cwd.strip()) / p

    return str(p), start_line, end_line, byte_offset


def _read_text_lines_bounded(path: Path, size: int) -> Tuple[List[str], int, bool]:
    """Return (lines, total_lines, partial_scan)."""
    if size <= FULL_SCAN_CAP_BYTES:
        with open(path, "rb") as f:
            raw = f.read()
        if _is_binary_sample(raw[:4096]):
            return [], 0, False
        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines()
        return lines, len(lines), False

    head_bytes = 64 * 1024
    tail_bytes = 256 * 1024
    with open(path, "rb") as f:
        head_raw = f.read(head_bytes)
        if _is_binary_sample(head_raw[:4096]):
            return [], 0, True
        f.seek(max(0, size - tail_bytes))
        tail_raw = f.read(tail_bytes)

    head_lines = head_raw.decode("utf-8", errors="replace").splitlines()
    tail_lines = tail_raw.decode("utf-8", errors="replace").splitlines()
    if len(tail_lines) > 1:
        tail_lines = tail_lines[1:]
    return head_lines + ["<<__TAIL_SPLIT__>>"] + tail_lines, -1, True


def _extract_timestamp(line: str) -> Optional[str]:
    m = TS_PREFIX_RE.match(line)
    if not m:
        return None
    return m.group(1) or m.group(2)


def _build_timeline_anchors(scan_pool: List[Tuple[Optional[int], str]]) -> Optional[str]:
    ts_points: List[Tuple[int, str]] = []
    for ln, text in scan_pool:
        if ln is None:
            continue
        ts = _extract_timestamp(text)
        if ts:
            ts_points.append((ln, ts))
    if len(ts_points) < 2:
        return None

    n = len(ts_points)
    if n <= LOG_TIMELINE_POINTS:
        chosen = ts_points
    else:
        idxs = sorted({round(i * (n - 1) / (LOG_TIMELINE_POINTS - 1)) for i in range(LOG_TIMELINE_POINTS)})
        chosen = [ts_points[i] for i in idxs]
    return " | ".join(f"L{ln}={ts}" for ln, ts in chosen)


def _line_template_key(line: str, is_jsonl: bool) -> Optional[str]:
    s = line.strip()
    if not s:
        return None

    if is_jsonl and s.startswith("{"):
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                tag_parts: List[str] = []
                for k in ("type", "event", "level", "kind", "status", "role", "name"):
                    v = obj.get(k)
                    if isinstance(v, (str, int, bool)) and len(str(v)) <= 32:
                        tag_parts.append(f"{k}={v}")
                keys_sig = ",".join(sorted(list(obj.keys()))[:6])
                if tag_parts:
                    return f"JSON[{', '.join(tag_parts[:3])}] keys=({keys_sig})"
                return f"JSON keys=({keys_sig})"
        except Exception:
            pass

    body = TS_PREFIX_RE.sub("", s, count=1).strip()
    if not body:
        return None

    tokens = body.split()
    sig: List[str] = []
    for tok in tokens:
        # Stop right before key=value payload dumps
        if "=" in tok and not tok.startswith("["):
            break
        if DYNAMIC_TOKEN_RE.match(tok):
            if sig:
                break
            continue
        # Keep structural prefixes, levels, loggers, and bracketed tags like [WAIT]
        sig.append(tok)
        if len(sig) >= 4:
            break
        # Stop shortly after a logger/tag token ending with ':' once we have >=3 tokens
        if tok.endswith(":") and len(sig) >= 3:
            break

    if not sig:
        return None
    return " ".join(sig)


def _build_template_profile(
    scan_pool: List[Tuple[Optional[int], str]], is_jsonl: bool
) -> Tuple[List[str], int]:
    """Return (formatted_lines, total_distinct_templates)."""
    counts: Counter = Counter()
    first_sample: Dict[str, Tuple[Optional[int], str]] = {}

    for ln, text in scan_pool:
        key = _line_template_key(text, is_jsonl=is_jsonl)
        if not key:
            continue
        counts[key] += 1
        if key not in first_sample:
            first_sample[key] = (ln, text)

    if not counts:
        return [], 0

    total_distinct = len(counts)
    ranked = counts.most_common()

    # Keep top frequent buckets plus up to 3 rare non-trivial buckets so low-count state transitions stay visible
    if len(ranked) <= LOG_MAX_TEMPLATES:
        selected = ranked
    else:
        top_k = LOG_MAX_TEMPLATES - 3
        selected = ranked[:top_k]
        selected_keys = {k for k, _ in selected}
        # Prefer low-count events (>=2 hits, or 1 hit if none) that aren't already shown
        rare_candidates = [(k, c) for k, c in ranked[top_k:] if k not in selected_keys]
        multi_rare = [(k, c) for k, c in rare_candidates if c >= 2]
        tail_pick = (multi_rare[:3] if len(multi_rare) >= 3 else rare_candidates[:3])
        selected = selected + tail_pick

    lines_out: List[str] = []
    for key, cnt in selected:
        ln, raw_sample = first_sample[key]
        ln_tag = f"L{ln}" if ln is not None else "TAIL"
        lines_out.append(f"{cnt:>5}x ({ln_tag:<6}) {_clip(raw_sample, 140)}")
    return lines_out, total_distinct


def _build_log_digest(
    path: Path,
    size: int,
    lines: List[str],
    total_lines: int,
    partial_scan: bool,
    requested_window: Optional[Tuple[int, int]] = None,
) -> str:
    ext = path.suffix.lower()
    is_tabular = ext in {".csv", ".tsv"}
    is_jsonl = ext in {".jsonl", ".ndjson"}

    if partial_scan and "<<__TAIL_SPLIT__>>" in lines:
        sep = lines.index("<<__TAIL_SPLIT__>>")
        head_pool = lines[:sep]
        tail_pool = lines[sep + 1:]
        head_slice = [(i + 1, l) for i, l in enumerate(head_pool[:LOG_HEAD_LINES])]
        tail_slice = [(None, l) for l in tail_pool[-LOG_TAIL_LINES:]]
        scan_pool: List[Tuple[Optional[int], str]] = [(None, l) for l in tail_pool]
        lines_label = f"unknown (> {_fmt_size(FULL_SCAN_CAP_BYTES)}; head/tail sampled)"
    else:
        head_slice = [(i + 1, l) for i, l in enumerate(lines[:LOG_HEAD_LINES])]
        tail_start = max(LOG_HEAD_LINES, total_lines - LOG_TAIL_LINES)
        tail_slice = [(tail_start + i + 1, l) for i, l in enumerate(lines[tail_start:])]
        scan_pool = [(i + 1, l) for i, l in enumerate(lines)]
        lines_label = str(total_lines)

    if requested_window is not None:
        ws, we = requested_window
        why_line = (
            f"Why: Wide log/data slice (L{ws}-L{we}, {we - ws + 1} lines > {LOG_SLICE_MAX_LINES}-line slice cap); "
            "replaced with structural profile to avoid context bloat."
        )
    else:
        why_line = (
            "Why: Large log/data file read without StartLine/EndLine; "
            "replaced with structural profile to avoid context bloat."
        )

    out: List[str] = [
        "[READ-FUSE: LOG/DATA PROFILE -- NOT FULL FILE]",
        f"Path: {path}",
        f"Size: {_fmt_size(size)} | Lines: {lines_label}",
        why_line,
        "",
    ]

    if is_tabular and head_slice:
        delim = "\t" if ext == ".tsv" else ","
        col_count = len(head_slice[0][1].split(delim))
        out.append(f"Tabular summary: ~{col_count} columns ({ext.lstrip('.').upper()})")
        out.append("")

    # 1. Timeline anchors (lets model jump directly to any timestamp window)
    if not is_tabular:
        anchors = _build_timeline_anchors(scan_pool)
        if anchors:
            out.append("--- TIMELINE ANCHORS (line=time) ---")
            out.append(anchors)
            out.append("")

    # 2. Message template frequency + 1 verbatim schema sample per template
    if not is_tabular:
        tmpl_lines, total_distinct = _build_template_profile(scan_pool, is_jsonl=is_jsonl)
        if tmpl_lines:
            scope = "tail 256KB" if partial_scan else "full file"
            out.append(
                f"--- MESSAGE TEMPLATES & FIELD SAMPLES ({scope}: {total_distinct} distinct; showing {len(tmpl_lines)}) ---"
            )
            out.extend(tmpl_lines)
            out.append("")

    # 3. Error / warning index (only if hits exist)
    if not is_tabular:
        counts: Dict[str, int] = {"ERROR": 0, "TRACEBACK": 0, "WARN": 0}
        hits: List[Tuple[Optional[int], str]] = []
        for ln, text in scan_pool:
            matched_any = False
            for label, pat in ERROR_PATTERNS:
                if pat.search(text):
                    counts[label] += 1
                    matched_any = True
            if matched_any:
                hits.append((ln, text))
        total_hits = sum(counts.values())
        if total_hits > 0:
            summary = ", ".join(f"{k}={v}" for k, v in counts.items() if v > 0)
            scope = "tail 256KB" if partial_scan else "full file"
            recent = hits[-LOG_MAX_ERROR_HITS:]
            out.append(f"--- ERROR / WARN INDEX ({scope}: {summary}; showing last {len(recent)}) ---")
            for ln, text in recent:
                prefix = f"L{ln}" if ln is not None else "TAIL"
                out.append(f"{prefix}: {_clip(text, 160)}")
            out.append("")

    # 4. Head & Tail previews
    if head_slice:
        out.append(f"--- HEAD (L1-L{len(head_slice)}) ---")
        for ln, text in head_slice:
            out.append(f"{ln}: {_clip(text)}")
        out.append("")

    if tail_slice:
        if tail_slice[0][0] is not None and tail_slice[-1][0] is not None:
            out.append(f"--- TAIL (L{tail_slice[0][0]}-L{tail_slice[-1][0]}) ---")
        else:
            out.append(f"--- TAIL (last {len(tail_slice)} lines) ---")
        for ln, text in tail_slice:
            prefix = f"{ln}: " if ln is not None else ""
            out.append(f"{prefix}{_clip(text)}")
        out.append("")

    out.append(
        f'Next steps: For timeline/event analysis across >{LOG_SLICE_MAX_LINES} lines, filter with '
        f'`rg -n "<pattern>" "{path}"` or a short Python script using the templates/fields above instead of paging with `read_file`. '
        f"For a targeted verbatim slice (<={LOG_SLICE_MAX_LINES} lines), call `read_file` with explicit `StartLine` and `EndLine`."
    )
    return "\n".join(out)


def _python_ast_outline(text: str) -> Optional[List[str]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None

    items: List[str] = []

    def _fmt_args(fn: ast.AST) -> str:
        args_node = getattr(fn, "args", None)
        if args_node is None:
            return ""
        names = [a.arg for a in getattr(args_node, "posonlyargs", [])]
        names += [a.arg for a in getattr(args_node, "args", [])]
        if getattr(args_node, "vararg", None):
            names.append("*" + args_node.vararg.arg)
        names += [a.arg for a in getattr(args_node, "kwonlyargs", [])]
        if getattr(args_node, "kwarg", None):
            names.append("**" + args_node.kwarg.arg)
        sig = ", ".join(names)
        if len(sig) > 70:
            sig = sig[:67] + "..."
        return sig

    for node in tree.body:
        start = getattr(node, "lineno", None)
        end = getattr(node, "end_lineno", start)
        if start is None:
            continue
        rng = f"L{start}-L{end}" if end and end != start else f"L{start}"
        if isinstance(node, ast.ClassDef):
            items.append(f"{rng:<14} class {node.name}")
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    cs = getattr(child, "lineno", None)
                    ce = getattr(child, "end_lineno", cs)
                    if cs is None:
                        continue
                    crng = f"L{cs}-L{ce}" if ce and ce != cs else f"L{cs}"
                    kw = "async def" if isinstance(child, ast.AsyncFunctionDef) else "def"
                    items.append(f"  {crng:<14} {kw} {child.name}({_fmt_args(child)})")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            kw = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
            items.append(f"{rng:<14} {kw} {node.name}({_fmt_args(node)})")
    return items


def _markdown_outline(lines: List[str]) -> List[str]:
    headings: List[Tuple[int, str]] = []
    in_fence = False
    for idx, line in enumerate(lines, 1):
        stripped = line.lstrip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if re.match(r"^#{1,4}\s+\S", line):
            headings.append((idx, _clip(line.strip(), 110)))

    items: List[str] = []
    total = len(lines)
    for i, (start, title) in enumerate(headings):
        end = headings[i + 1][0] - 1 if i + 1 < len(headings) else total
        rng = f"L{start}-L{end}"
        items.append(f"{rng:<14} {title}")
    return items


def _regex_outline(lines: List[str], family: str) -> List[str]:
    patterns = SYMBOL_PATTERNS.get(family, [])
    if not patterns:
        return []
    items: List[str] = []
    for idx, line in enumerate(lines, 1):
        for pat in patterns:
            if pat.search(line):
                items.append(f"L{idx:<13} {_clip(line.strip(), 120)}")
                break
    return items


def _build_monolith_outline(
    path: Path, size: int, lines: List[str], total_lines: int, partial_scan: bool
) -> Optional[str]:
    ext = path.suffix.lower()
    if partial_scan and "<<__TAIL_SPLIT__>>" in lines:
        return _build_log_digest(path, size, lines, total_lines, partial_scan)

    out: List[str] = [
        "[READ-FUSE: STRUCTURAL OUTLINE -- NOT VERBATIM SOURCE]",
        f"Path: {path}",
        f"Size: {_fmt_size(size)} | Lines: {total_lines}",
        f"Why: File exceeds single-read ceiling (>{SOURCE_MAX_LINES} lines or >{_fmt_size(SOURCE_MAX_BYTES)}) with no StartLine/EndLine provided.",
        "",
    ]

    top_n = min(SOURCE_TOP_LINES, total_lines)
    if top_n > 0:
        out.append(f"--- TOP PREVIEW (L1-L{top_n}) ---")
        for i in range(top_n):
            out.append(f"{i + 1}: {_clip(lines[i])}")
        out.append("")

    outline: List[str] = []
    if ext == ".py":
        ast_items = _python_ast_outline("\n".join(lines))
        outline = ast_items if ast_items is not None else _regex_outline(lines, "py_fallback")
    elif ext in {".md", ".mdx"}:
        outline = _markdown_outline(lines)
    elif ext in EXT_TO_FAMILY:
        outline = _regex_outline(lines, EXT_TO_FAMILY[ext])

    # Avoid blind head/tail chopping when no structural outline exists and the file fits under the byte ceiling
    if not outline and size <= SOURCE_MAX_BYTES:
        return None

    if outline:
        shown = outline[:MAX_OUTLINE_ITEMS]
        out.append(f"--- OUTLINE ({len(outline)} symbols/sections) ---")
        out.extend(shown)
        if len(outline) > MAX_OUTLINE_ITEMS:
            out.append(f"... (+{len(outline) - MAX_OUTLINE_ITEMS} more; use `rg -n` to locate specific symbols)")
        out.append("")
    else:
        tail_n = min(20, max(0, total_lines - top_n))
        if tail_n > 0:
            start = total_lines - tail_n
            out.append(f"--- TAIL PREVIEW (L{start + 1}-L{total_lines}) ---")
            for i in range(start, total_lines):
                out.append(f"{i + 1}: {_clip(lines[i])}")
            out.append("")

    out.append(
        "Next steps: Call `read_file` with explicit `StartLine` and `EndLine` on the exact range(s) you need before editing "
        "(or pass `StartLine=1, EndLine=800` to read verbatim from the start)."
    )
    return "\n".join(out)


def evaluate_file(
    file_path: str,
    start_line: Optional[int] = None,
    end_line: Optional[int] = None,
    byte_offset: Optional[int] = None,
) -> Optional[str]:
    """Return replacement text if the fuse should fire, or None to pass through."""
    path = Path(file_path)
    if not path.is_file():
        return None

    track = _classify_track(path)
    if track == "binary":
        return None

    has_any_range = (
        start_line is not None or end_line is not None or byte_offset is not None
    )

    # Track B & C (source code & docs): ANY explicit range/offset always passes through
    if track == "source_doc" and has_any_range:
        return None

    try:
        size = path.stat().st_size
    except OSError:
        return None

    # Track A (logs, data streams, lockfiles, minified bundles)
    if track in ("log_data", "bulky_data"):
        threshold = LOG_DATA_MAX_BYTES if track == "log_data" else BULKY_DATA_MAX_BYTES
        if size <= threshold:
            return None

        # Check targeted slice vs wide-window read
        if has_any_range:
            if byte_offset is not None and start_line is None and end_line is None:
                return None
            eff_start = max(1, start_line or 1)
            eff_end = end_line if end_line is not None else (eff_start + SOURCE_MAX_LINES - 1)
            if eff_end < eff_start:
                return None
            # Quick pass-through for explicitly targeted slices (<=250 lines)
            if (eff_end - eff_start + 1) <= LOG_SLICE_MAX_LINES:
                return None

        lines, total_lines, partial_scan = _read_text_lines_bounded(path, size)
        if not lines:
            return None

        requested_window: Optional[Tuple[int, int]] = None
        if has_any_range:
            eff_start = max(1, start_line or 1)
            if not partial_scan and total_lines > 0:
                eff_end = min(end_line if end_line is not None else total_lines, total_lines)
                if eff_end < eff_start:
                    return None
                if (eff_end - eff_start + 1) <= LOG_SLICE_MAX_LINES:
                    return None
                slice_bytes = sum(len(l.encode("utf-8", errors="replace")) + 1 for l in lines[eff_start - 1 : eff_end])
                if slice_bytes <= threshold:
                    return None
            else:
                eff_end = end_line if end_line is not None else (eff_start + SOURCE_MAX_LINES - 1)
            requested_window = (eff_start, eff_end)

        return _build_log_digest(
            path, size, lines, total_lines, partial_scan, requested_window=requested_window
        )

    # Track B vs Track C (source code & docs, bare call only)
    if size <= FULL_SCAN_CAP_BYTES:
        with open(path, "rb") as f:
            raw = f.read()
        if _is_binary_sample(raw[:4096]):
            return None
        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines()
        total_lines = len(lines)
        if size <= SOURCE_MAX_BYTES and total_lines <= SOURCE_MAX_LINES:
            return None
        return _build_monolith_outline(path, size, lines, total_lines, partial_scan=False)

    lines, total_lines, partial_scan = _read_text_lines_bounded(path, size)
    if not lines:
        return None
    return _build_monolith_outline(path, size, lines, total_lines, partial_scan)


def main() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--harness", default="agy", choices=["agy"])
    parser.add_argument("--inspect", default="", help="Inspect a file directly and print replacement or PASS-THROUGH")
    parser.add_argument("--start", type=int, default=None, help="Optional StartLine for --inspect")
    parser.add_argument("--end", type=int, default=None, help="Optional EndLine for --inspect")
    args, _ = parser.parse_known_args()

    if args.inspect:
        res = evaluate_file(args.inspect, start_line=args.start, end_line=args.end)
        if res is None:
            print("PASS-THROUGH")
        else:
            print(res)
        return

    try:
        raw = sys.stdin.read()
        payload: Dict[str, Any] = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
    except Exception:
        print("{}")
        return

    try:
        if payload.get("error"):
            print("{}")
            return

        file_path, start_line, end_line, byte_offset = _extract_args(payload)
        if not file_path:
            print("{}")
            return

        replacement = evaluate_file(
            file_path, start_line=start_line, end_line=end_line, byte_offset=byte_offset
        )
        if replacement is None:
            print("{}")
            return

        out = {"overwriteResult": replacement}
        print(json.dumps(out, ensure_ascii=False))
    except Exception:
        print("{}")


if __name__ == "__main__":
    main()
