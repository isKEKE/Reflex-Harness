#!/usr/bin/env python3
"""Read-only Antigravity (AGY) telemetry auditor for Topic 002 (read-fuse).

Mines local AGY transcripts under ~/.gemini/antigravity/brain/*/.system_generated/logs/
to quantify before/after read-fuse effectiveness without emitting any file paths,
session UUIDs, or private transcript text:
  - Total read_file calls, sliced read ratio, and 46 KB truncation rate
  - Genuine `[READ-FUSE: ...]` trigger count & pass-through rate
  - Track A (Log/Data Profile) vs Track C (Monolith Outline) breakdown by extension
  - Aggregate original file bytes intercepted vs replacement digest bytes returned

Usage:
  python auditors/audit_read_fuse.py --cutoff 2026-12-16T10:00:00Z --save-json topics/002-read-fuse/data/compare_2026-12-29.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_BRAIN_DIR = Path.home() / ".gemini" / "antigravity" / "brain"
DEFAULT_CUTOFF_UTC = "2026-12-16T10:00:00+00:00"

LOG_PROFILE_MARKER = "[READ-FUSE: LOG/DATA PROFILE"
OUTLINE_MARKER = "[READ-FUSE: STRUCTURAL OUTLINE"
SIZE_RE = re.compile(r"^Size:\s*([0-9]+(?:\.[0-9]+)?)\s*(B|KB|MB|GB)\b", re.IGNORECASE | re.MULTILINE)
PATH_RE = re.compile(r"^Path:\s*(.+)$", re.MULTILINE)


def _parse_iso(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _parse_size_bytes(content: str) -> Optional[int]:
    m = SIZE_RE.search(content)
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).upper()
    mult = {"B": 1, "KB": 1024, "MB": 1024 * 1024, "GB": 1024 * 1024 * 1024}.get(unit, 1)
    return int(round(val * mult))


def _parse_ext(content: str) -> str:
    m = PATH_RE.search(content)
    if not m:
        return "(unknown)"
    raw_p = m.group(1).strip().strip('"').strip("'")
    name = raw_p.replace("\\", "/").rsplit("/", 1)[-1]
    low = name.lower()
    if low.endswith(".min.js"):
        return ".min.js"
    if low.endswith(".min.css"):
        return ".min.css"
    if "." in name:
        return "." + low.rsplit(".", 1)[-1]
    return "(noext)"


def _is_genuine_fuse_output(content: str) -> Optional[str]:
    """Return track kind if GENERIC record is an actual read_fuse overwriteResult, else None."""
    if LOG_PROFILE_MARKER in content:
        kind = "track_a_log_profile"
    elif OUTLINE_MARKER in content:
        kind = "track_c_monolith_outline"
    else:
        return None
    # Exclude reading read_fuse.py / test_read_fuse.py source or shell stdout quoting the marker
    if "Showing lines " in content or "Command exited with code" in content:
        return None
    if not PATH_RE.search(content) or not SIZE_RE.search(content):
        return None
    return kind


def _empty_bucket() -> Dict[str, Any]:
    return {
        "sessions": 0,
        "total_reads": 0,
        "reads_sliced": 0,
        "trunc_46k": 0,
        "fuse_sessions": 0,
        "fuse_triggers_total": 0,
        "by_track": Counter(),
        "by_extension": Counter(),
        "measured_triggers": 0,
        "original_bytes_total": 0,
        "digest_bytes_total": 0,
    }


def _finalize_bucket(b: Dict[str, Any]) -> Dict[str, Any]:
    total_reads = b["total_reads"]
    triggers = b["fuse_triggers_total"]
    orig_b = b["original_bytes_total"]
    dig_b = b["digest_bytes_total"]
    saved_b = max(0, orig_b - dig_b)
    return {
        "sessions": b["sessions"],
        "total_reads": total_reads,
        "reads_sliced": b["reads_sliced"],
        "read_range_pct": round(100.0 * b["reads_sliced"] / total_reads, 1) if total_reads else 0.0,
        "trunc_46k": b["trunc_46k"],
        "trunc_46k_per_1000_reads": round(1000.0 * b["trunc_46k"] / total_reads, 2) if total_reads else 0.0,
        "fuse_sessions": b["fuse_sessions"],
        "fuse_triggers_total": triggers,
        "fuse_trigger_rate_pct": round(100.0 * triggers / total_reads, 2) if total_reads else 0.0,
        "pass_through_rate_pct": round(100.0 * max(0, total_reads - triggers) / total_reads, 2) if total_reads else 100.0,
        "by_track": dict(sorted(b["by_track"].items())),
        "by_extension": dict(sorted(b["by_extension"].items(), key=lambda kv: (-kv[1], kv[0]))),
        "bytes_accounting": {
            "measured_triggers": b["measured_triggers"],
            "original_bytes_total": orig_b,
            "digest_bytes_total": dig_b,
            "bytes_saved_total": saved_b,
            "size_reduction_pct": round(100.0 * saved_b / orig_b, 1) if orig_b else 0.0,
            "est_tokens_saved_conservative": saved_b // 4,
        },
    }


def analyze_read_fuse(brain_dir: Path, cutoff_utc: datetime) -> Dict[str, Any]:
    """Scan brain_dir read-only and produce sanitized aggregate before/after read-fuse metrics."""
    before = _empty_bucket()
    after = _empty_bucket()
    skipped_missing_transcript = 0

    try:
        entries = list(brain_dir.iterdir())
    except OSError:
        entries = []

    for entry in entries:
        try:
            if not entry.is_dir():
                continue
            tf = entry / ".system_generated" / "logs" / "transcript.jsonl"
            if not tf.is_file():
                skipped_missing_transcript += 1
                continue
            raw_text = tf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            skipped_missing_transcript += 1
            continue

        recs: List[Dict[str, Any]] = []
        first_ts: Optional[str] = None
        for line in raw_text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            recs.append(obj)
            if first_ts is None and obj.get("created_at"):
                first_ts = str(obj["created_at"])

        if not recs:
            continue
        first_dt = _parse_iso(first_ts or "")
        if first_dt is None:
            continue

        bucket = after if first_dt >= cutoff_utc else before
        bucket["sessions"] += 1
        session_fused = False

        for r in recs:
            rtype = str(r.get("type") or "")
            if rtype == "PLANNER_RESPONSE":
                for tc in r.get("tool_calls") or []:
                    nm = str(tc.get("name") or "")
                    if nm in ("read_file", "view_file"):
                        bucket["total_reads"] += 1
                        args = tc.get("args") or {}
                        if isinstance(args, dict) and (
                            "StartLine" in args
                            or "EndLine" in args
                            or "start_line" in args
                            or "end_line" in args
                        ):
                            bucket["reads_sliced"] += 1
            elif rtype == "GENERIC":
                content = str(r.get("content") or "")
                if "truncated at the 46080-byte limit" in content:
                    bucket["trunc_46k"] += 1
                kind = _is_genuine_fuse_output(content)
                if kind is not None:
                    session_fused = True
                    bucket["fuse_triggers_total"] += 1
                    bucket["by_track"][kind] += 1
                    bucket["by_extension"][_parse_ext(content)] += 1
                    orig_sz = _parse_size_bytes(content)
                    if orig_sz is not None:
                        # Strip AGY Created/Completed wrapper lines when measuring digest size
                        marker = LOG_PROFILE_MARKER if kind == "track_a_log_profile" else OUTLINE_MARKER
                        idx = content.find(marker)
                        digest_text = content[idx:] if idx >= 0 else content
                        bucket["measured_triggers"] += 1
                        bucket["original_bytes_total"] += orig_sz
                        bucket["digest_bytes_total"] += len(digest_text.encode("utf-8", errors="replace"))

        if session_fused:
            bucket["fuse_sessions"] += 1

    b_fin = _finalize_bucket(before)
    a_fin = _finalize_bucket(after)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "cutoff_utc": cutoff_utc.isoformat(),
        "skipped_missing_transcript": skipped_missing_transcript,
        "before": b_fin,
        "after": a_fin,
        "delta": {
            "trunc_46k_per_1000_reads_delta": round(
                a_fin["trunc_46k_per_1000_reads"] - b_fin["trunc_46k_per_1000_reads"], 2
            ),
            "read_range_pp": round(a_fin["read_range_pct"] - b_fin["read_range_pct"], 1),
            "fuse_triggers_after": a_fin["fuse_triggers_total"],
            "size_reduction_pct_on_fused": a_fin["bytes_accounting"]["size_reduction_pct"],
        },
    }


def _print_report(data: Dict[str, Any]) -> None:
    for label, key in [("BEFORE read-fuse", "before"), ("AFTER read-fuse", "after")]:
        b = data[key]
        ba = b["bytes_accounting"]
        print(f"=== {label} ===")
        print(
            f"  Sessions: {b['sessions']} | Reads: {b['total_reads']} "
            f"(sliced {b['read_range_pct']}%) | 46KB trunc: {b['trunc_46k']} "
            f"({b['trunc_46k_per_1000_reads']}/1K reads)"
        )
        print(
            f"  Fuse triggers: {b['fuse_triggers_total']} across {b['fuse_sessions']} sessions "
            f"({b['fuse_trigger_rate_pct']}% triggered / {b['pass_through_rate_pct']}% pass-through)"
        )
        if b["by_track"]:
            print(f"  By track: {b['by_track']} | By ext: {b['by_extension']}")
        if ba["measured_triggers"]:
            print(
                f"  Payload reduction ({ba['measured_triggers']} measured): "
                f"{ba['original_bytes_total']:,} B -> {ba['digest_bytes_total']:,} B "
                f"(-{ba['size_reduction_pct']}%, ~{ba['est_tokens_saved_conservative']:,} tok saved)"
            )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="Read-only AGY telemetry auditor for Topic 002 (read-fuse).")
    parser.add_argument("--brain-dir", type=Path, default=DEFAULT_BRAIN_DIR, help="Path to AGY brain directory")
    parser.add_argument("--cutoff", default=DEFAULT_CUTOFF_UTC, help="UTC ISO cutoff timestamp for read-fuse deployment")
    parser.add_argument("--save-json", metavar="PATH", help="Save sanitized aggregate before/after JSON")
    args = parser.parse_args()

    if not args.brain_dir.is_dir():
        print(f"Brain dir not found: {args.brain_dir}", file=sys.stderr)
        return 1

    cutoff_dt = _parse_iso(args.cutoff)
    if cutoff_dt is None:
        print(f"Invalid --cutoff timestamp: {args.cutoff}", file=sys.stderr)
        return 1

    data = analyze_read_fuse(args.brain_dir, cutoff_dt)
    _print_report(data)

    if args.save_json:
        out_path = Path(args.save_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nSaved read-fuse telemetry to: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
