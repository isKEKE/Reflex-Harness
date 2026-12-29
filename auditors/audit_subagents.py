#!/usr/bin/env python3
"""Read-only Antigravity (AGY) subagent & workflow telemetry auditor.

Mines local AGY transcripts under ~/.gemini/antigravity/brain/*/.system_generated/logs/
to quantify empirical subagent baselines for Topic 004 (Subagent Scalpel):
  - Invocation distribution by TypeName, requested Model, and resolved child model
  - Default-flagship inherit rate on non-browser/non-image subagents
  - Token & step economics per model tier (cold-start floor, fresh input, cache, output)
  - Evidence & return-bloat telemetry (prose-only vs disk-writing, oversized send_message,
    hidden child tool errors)
  - Hook leakage in child sessions (L0 memory, env_probe, model_routing)
  - Recent active model catalog drift (models observed in transcripts)

Modes:
  --save-baseline <path>   Freeze aggregate baseline snapshot JSON
  --compare <path>         Compare post-cutoff sessions against a saved baseline
  --session <uuid>         Deep-dive one parent conversation and all its children
  --days <N>               Restrict scan to sessions modified within last N days
  (default)                Print aggregate subagent summary
"""

import argparse
import json
import os
import re
import statistics
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

DEFAULT_BRAIN_DIR = Path.home() / ".gemini" / "antigravity" / "brain"

CREATED_SUBAGENT_RE = re.compile(
    r'Created the following subagent:\s*\{[^}]*?"conversationId"\s*:\s*"([0-9a-f-]{36})"',
    re.IGNORECASE | re.DOTALL,
)
SENDER_UUID_RE = re.compile(
    r"sender=([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:\s|$)",
    re.IGNORECASE,
)

EDIT_TOOLS = {
    "write_file",
    "write_to_file",
    "edit_file",
    "replace_file_content",
    "multi_replace_file_content",
}
NON_WORK_TYPES = {"browser", "image-generator"}
BLOAT_REPLY_CHARS = 6000


def _decode_arg_str(val: Any) -> str:
    """Safely unwrap AGY JSON-encoded tool arg strings."""
    if val is None:
        return ""
    if not isinstance(val, str):
        return str(val)
    s = val.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded.strip()
        except Exception:
            return s[1:-1].replace("\\\\", "\\").strip()
    return s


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


def _load_records(brain_dir: Path, cid: str, prefer_full: bool = False) -> List[Dict[str, Any]]:
    logs_dir = brain_dir / cid / ".system_generated" / "logs"
    order = ["transcript_full.jsonl", "transcript.jsonl"] if prefer_full else ["transcript.jsonl", "transcript_full.jsonl"]
    for name in order:
        p = logs_dir / name
        try:
            if not p.is_file():
                continue
            out: List[Dict[str, Any]] = []
            with p.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                        if isinstance(obj, dict):
                            out.append(obj)
                    except Exception:
                        continue
            return out
        except OSError:
            continue
    return []


def _classify_model_family(model_name: str) -> str:
    low = (model_name or "").lower()
    if not low:
        return "unknown"
    if "carbon" in low:
        return "carbon"
    if "neon" in low:
        return "neon"
    if "helium" in low:
        return "helium"
    if "hydrogen" in low or "flash" in low:
        return "hydrogen_flash"
    if "claude" in low or "opus" in low or "sonnet" in low:
        return "claude"
    if "gpt" in low or "codex" in low:
        return "openai"
    return "other"


def _inspect_child(brain_dir: Path, cid: str) -> Optional[Dict[str, Any]]:
    """Inspect a spawned child subagent transcript (using full log when present for exact reply size)."""
    recs = _load_records(brain_dir, cid, prefer_full=True)
    if not recs:
        return None

    models: Counter = Counter()
    in_tok = 0
    cache_tok = 0
    out_tok = 0
    reads = 0
    cmds = 0
    cmd_errors = 0
    tool_errors = 0
    written_files: List[str] = []
    seen_writes: Set[str] = set()
    reply_lengths: List[int] = []
    hook_l0 = False
    hook_env = False
    hook_router = False
    hook_blackbox = False

    for r in recs:
        rtype = str(r.get("type") or "")
        status = str(r.get("status") or "").upper()
        content = str(r.get("content") or "")

        if rtype == "SYSTEM_MESSAGE":
            if "<personal_memory_l0_index>" in content:
                hook_l0 = True
            if "<local_env_capabilities>" in content:
                hook_env = True
            if "<subagent_model_routing>" in content and "</subagent_model_routing>" in content:
                hook_router = True
            if "<subagent_blackbox_index>" in content and (
                "</subagent_blackbox_index>" in content
                or "Objective execution receipts for newly returned subagents" in content
            ):
                hook_blackbox = True
        elif rtype == "PLANNER_RESPONSE":
            if r.get("model"):
                models[str(r["model"])] += 1
            in_tok += int(r.get("input_tokens") or 0)
            cache_tok += int(r.get("cache_read_tokens") or 0)
            out_tok += int(r.get("output_tokens") or 0)
            for tc in r.get("tool_calls") or []:
                nm = str(tc.get("name") or "")
                args = tc.get("args") or tc.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                if not isinstance(args, dict):
                    args = {}
                if nm in ("read_file", "view_file"):
                    reads += 1
                elif nm == "run_command":
                    cmds += 1
                elif nm in EDIT_TOOLS:
                    raw_p = _decode_arg_str(args.get("Path") or args.get("TargetFile") or "")
                    if raw_p:
                        base = os.path.basename(raw_p)
                        if base not in seen_writes:
                            seen_writes.add(base)
                            written_files.append(base)
                elif nm == "send_message":
                    msg = _decode_arg_str(args.get("Message") or "")
                    if msg:
                        reply_lengths.append(len(msg))
        elif rtype == "GENERIC":
            if status == "ERROR":
                tool_errors += 1
            if "Command exited with code" in content and "Command exited with code 0" not in content:
                cmd_errors += 1

    primary_model = models.most_common(1)[0][0] if models else ""
    return {
        "cid": cid,
        "steps": len(recs),
        "models": dict(models),
        "primary_model": primary_model,
        "model_family": _classify_model_family(primary_model),
        "input_tokens": in_tok,
        "cache_read_tokens": cache_tok,
        "output_tokens": out_tok,
        "reads": reads,
        "cmds": cmds,
        "cmd_errors": cmd_errors,
        "tool_errors": tool_errors,
        "had_errors": (cmd_errors + tool_errors) > 0,
        "written_files": written_files,
        "wrote_disk": len(written_files) > 0,
        "reply_lengths": reply_lengths,
        "total_reply_chars": sum(reply_lengths),
        "max_reply_chars": max(reply_lengths) if reply_lengths else 0,
        "hook_l0": hook_l0,
        "hook_env": hook_env,
        "hook_router": hook_router,
        "hook_blackbox": hook_blackbox,
    }


def _analyze_parent_session(brain_dir: Path, cid: str) -> Optional[Dict[str, Any]]:
    """Analyze a single conversation for subagent, workflow, and swarm orchestrations."""
    recs = _load_records(brain_dir, cid, prefer_full=False)
    if not recs:
        return None

    first_ts: Optional[str] = None
    last_ts: Optional[str] = None
    parent_models: Counter = Counter()
    invocations: List[Dict[str, Any]] = []
    pending_batch: List[Dict[str, Any]] = []
    child_to_inv: Dict[str, Dict[str, Any]] = {}
    define_count = 0
    workflow_count = 0
    swarm_count = 0
    created_child_ids: List[str] = []
    replied_child_ids: List[str] = []
    blackbox_injected = 0
    has_user_input = False

    for r in recs:
        ts = r.get("created_at")
        if ts:
            if not first_ts:
                first_ts = ts
            last_ts = ts
        rtype = str(r.get("type") or "")
        content = str(r.get("content") or "")

        if rtype == "USER_INPUT":
            has_user_input = True
        elif rtype == "PLANNER_RESPONSE":
            if r.get("model"):
                parent_models[str(r["model"])] += 1
            turn_batch: List[Dict[str, Any]] = []
            for tc in r.get("tool_calls") or []:
                nm = str(tc.get("name") or "")
                args = tc.get("args") or tc.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                if not isinstance(args, dict):
                    args = {}
                if nm == "invoke_subagent":
                    raw_model = args.get("Model")
                    req_model = _decode_arg_str(raw_model) if raw_model is not None else "<omitted>"
                    if not req_model:
                        req_model = "<omitted>"
                    inv_obj = {
                        "step": r.get("step_index"),
                        "type_name": _decode_arg_str(args.get("TypeName")) or "unknown",
                        "role": _decode_arg_str(args.get("Role")),
                        "requested_model": req_model,
                        "workspace": _decode_arg_str(args.get("Workspace")) or "inherit",
                    }
                    invocations.append(inv_obj)
                    turn_batch.append(inv_obj)
                elif nm == "define_subagent":
                    define_count += 1
                elif nm == "run_workflow":
                    workflow_count += 1
                elif nm == "swarm":
                    swarm_count += 1
            if turn_batch:
                pending_batch = turn_batch
        elif rtype == "GENERIC":
            for m in CREATED_SUBAGENT_RE.finditer(content):
                sub = m.group(1)
                if sub != cid and sub not in created_child_ids:
                    created_child_ids.append(sub)
                    if pending_batch:
                        child_to_inv[sub] = pending_batch.pop(0)
        elif rtype == "SYSTEM_MESSAGE":
            if "<subagent_blackbox_index>" in content and (
                "</subagent_blackbox_index>" in content
                or "Objective execution receipts for newly returned subagents" in content
            ):
                blackbox_injected += 1
            for m in SENDER_UUID_RE.finditer(content):
                sub = m.group(1)
                if sub != cid and sub not in replied_child_ids:
                    replied_child_ids.append(sub)

    return {
        "cid": cid,
        "first_ts": first_ts,
        "last_ts": last_ts,
        "parent_models": dict(parent_models),
        "invocations": invocations,
        "define_count": define_count,
        "workflow_count": workflow_count,
        "swarm_count": swarm_count,
        "created_child_ids": created_child_ids,
        "child_to_inv": child_to_inv,
        "replied_child_ids": replied_child_ids,
        "blackbox_injected": blackbox_injected if has_user_input else 0,
    }


def _aggregate(
    brain_dir: Path,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
) -> Dict[str, Any]:
    skipped_missing_transcript = 0
    transcript_entries: List[Tuple[Path, float]] = []
    try:
        brain_entries = list(brain_dir.iterdir())
    except OSError:
        brain_entries = []

    for entry in brain_entries:
        try:
            if not entry.is_dir():
                continue
            tf = entry / ".system_generated" / "logs" / "transcript.jsonl"
            st = tf.stat()
            if not tf.is_file():
                skipped_missing_transcript += 1
                continue
            transcript_entries.append((tf, st.st_mtime))
        except OSError:
            skipped_missing_transcript += 1
            continue

    transcript_entries.sort(key=lambda item: item[1], reverse=True)

    sessions_scanned = 0
    orchestrator_sessions = 0
    workflow_sessions = 0
    swarm_sessions = 0
    total_invocations = 0
    total_workflows = 0
    total_swarms = 0
    total_defines = 0
    blackbox_sessions = 0

    by_type: Counter = Counter()
    by_requested_model: Counter = Counter()
    by_type_and_req_model: Counter = Counter()
    work_invocations = 0
    work_default_or_inherit = 0
    work_explicit_light = 0
    work_explicit_flagship = 0
    observed_models_recent: Counter = Counter()

    child_map: Dict[str, Dict[str, Any]] = {}
    child_meta_from_parent: Dict[str, Dict[str, Any]] = {}
    recent_cutoff = datetime.now(timezone.utc) - timedelta(days=14)

    for tf, mtime in transcript_entries:
        cid = tf.parents[2].name
        # Fast pre-filter by cached file mtime when since is set (mtime >= first_ts always)
        if since:
            mtime_dt = datetime.fromtimestamp(mtime, tz=timezone.utc)
            if mtime_dt < since:
                continue

        res = _analyze_parent_session(brain_dir, cid)
        if not res:
            continue
        first_dt = _parse_iso(str(res.get("first_ts") or ""))
        if since and (not first_dt or first_dt < since):
            continue
        if until and (not first_dt or first_dt >= until):
            continue

        sessions_scanned += 1
        if first_dt and first_dt >= recent_cutoff:
            for m, cnt in res["parent_models"].items():
                observed_models_recent[m] += cnt

        invs = res["invocations"]
        if invs:
            orchestrator_sessions += 1
        if res["workflow_count"] > 0:
            workflow_sessions += 1
        if res["swarm_count"] > 0:
            swarm_sessions += 1
        if res["blackbox_injected"] > 0:
            blackbox_sessions += 1

        total_invocations += len(invs)
        total_workflows += res["workflow_count"]
        total_swarms += res["swarm_count"]
        total_defines += res["define_count"]

        for idx, inv in enumerate(invs):
            tn = inv["type_name"]
            rm = inv["requested_model"]
            by_type[tn] += 1
            by_requested_model[rm] += 1
            by_type_and_req_model[f"{tn}:{rm}"] += 1

            if tn not in NON_WORK_TYPES:
                work_invocations += 1
                low_rm = rm.lower()
                if rm in ("<omitted>", "inherit"):
                    work_default_or_inherit += 1
                elif any(k in low_rm for k in ("flash", "hydrogen", "helium")):
                    work_explicit_light += 1
                else:
                    work_explicit_flagship += 1

        for child_cid, inv in res["child_to_inv"].items():
            child_meta_from_parent[child_cid] = {
                "parent": cid,
                "type_name": inv["type_name"],
                "role": inv["role"],
                "requested_model": inv["requested_model"],
            }

        for child_cid in res["created_child_ids"]:
            if child_cid not in child_map:
                cinfo = _inspect_child(brain_dir, child_cid)
                if cinfo:
                    child_map[child_cid] = cinfo
                    if first_dt and first_dt >= recent_cutoff:
                        for m, cnt in cinfo["models"].items():
                            observed_models_recent[m] += cnt

    # Aggregate child metrics
    children = list(child_map.values())
    child_by_family: Counter = Counter()
    child_tokens_by_family: Dict[str, Dict[str, int]] = {}
    work_children_in: List[int] = []
    flash_children_in: List[int] = []
    work_children_count = 0
    work_children_wrote_disk = 0
    work_children_had_errors = 0
    oversized_replies = 0
    max_reply_chars = 0
    hook_l0_leaks = 0
    hook_env_count = 0
    hook_router_leaks = 0
    hook_blackbox_leaks = 0

    for ch in children:
        fam = ch["model_family"]
        child_by_family[fam] += 1
        bucket = child_tokens_by_family.setdefault(
            fam, {"count": 0, "input_tokens": 0, "cache_read_tokens": 0, "output_tokens": 0}
        )
        bucket["count"] += 1
        bucket["input_tokens"] += ch["input_tokens"]
        bucket["cache_read_tokens"] += ch["cache_read_tokens"]
        bucket["output_tokens"] += ch["output_tokens"]

        if ch["hook_l0"]:
            hook_l0_leaks += 1
        if ch["hook_env"]:
            hook_env_count += 1
        if ch["hook_router"]:
            hook_router_leaks += 1
        if ch["hook_blackbox"]:
            hook_blackbox_leaks += 1

        meta = child_meta_from_parent.get(ch["cid"], {})
        tn = meta.get("type_name", "unknown")
        if tn not in NON_WORK_TYPES:
            work_children_count += 1
            if ch["input_tokens"] > 0:
                work_children_in.append(ch["input_tokens"])
            if fam in ("hydrogen_flash", "helium") and ch["input_tokens"] > 0:
                flash_children_in.append(ch["input_tokens"])
            if ch["wrote_disk"]:
                work_children_wrote_disk += 1
            if ch["had_errors"]:
                work_children_had_errors += 1
            if ch["max_reply_chars"] >= BLOAT_REPLY_CHARS:
                oversized_replies += 1
            if ch["max_reply_chars"] > max_reply_chars:
                max_reply_chars = ch["max_reply_chars"]

    def _pct(num: int, den: int) -> float:
        return round(100.0 * num / den, 1) if den else 0.0

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "since": since.isoformat() if since else None,
        "until": until.isoformat() if until else None,
        "sessions_scanned": sessions_scanned,
        "skipped_missing_transcript": skipped_missing_transcript,
        "orchestrator_sessions": orchestrator_sessions,
        "workflow_sessions": workflow_sessions,
        "swarm_sessions": swarm_sessions,
        "blackbox_active_sessions": blackbox_sessions,
        "total_invocations": total_invocations,
        "total_workflows": total_workflows,
        "total_swarms": total_swarms,
        "total_defines": total_defines,
        "by_type": dict(by_type),
        "by_requested_model": dict(by_requested_model),
        "by_type_and_requested_model": dict(by_type_and_req_model),
        "work_subagents": {
            "invocations": work_invocations,
            "default_or_inherit": work_default_or_inherit,
            "default_or_inherit_pct": _pct(work_default_or_inherit, work_invocations),
            "explicit_light": work_explicit_light,
            "explicit_light_pct": _pct(work_explicit_light, work_invocations),
            "explicit_flagship": work_explicit_flagship,
            "resolved_children": work_children_count,
            "wrote_disk": work_children_wrote_disk,
            "wrote_disk_pct": _pct(work_children_wrote_disk, work_children_count),
            "had_hidden_errors": work_children_had_errors,
            "had_hidden_errors_pct": _pct(work_children_had_errors, work_children_count),
            "oversized_replies_ge_6k": oversized_replies,
            "max_reply_chars": max_reply_chars,
            "median_input_tokens": int(statistics.median(work_children_in)) if work_children_in else 0,
            "light_cold_start_min_input": min(flash_children_in) if flash_children_in else 0,
            "light_cold_start_median_input": int(statistics.median(flash_children_in)) if flash_children_in else 0,
        },
        "children_total": len(children),
        "children_by_family": dict(child_by_family),
        "children_tokens_by_family": child_tokens_by_family,
        "hook_telemetry_in_children": {
            "l0_memory_leaks": hook_l0_leaks,
            "router_probe_leaks": hook_router_leaks,
            "blackbox_leaks": hook_blackbox_leaks,
            "env_probe_injected": hook_env_count,
            "children_checked": len(children),
        },
        "recent_14d_observed_models": dict(observed_models_recent.most_common()),
    }


def _print_summary(data: Dict[str, Any], label: str = "AGY Subagent Telemetry") -> None:
    ws = data["work_subagents"]
    ht = data["hook_telemetry_in_children"]
    skipped = int(data.get("skipped_missing_transcript") or 0)
    skip_note = f" (skipped missing transcript: {skipped})" if skipped else ""
    print(f"=== {label} ===")
    print(
        f"Sessions scanned: {data['sessions_scanned']}{skip_note} | "
        f"Orchestrators: {data['orchestrator_sessions']} | "
        f"Workflows: {data['total_workflows']} ({data['workflow_sessions']} convs) | "
        f"Swarms: {data['total_swarms']} ({data['swarm_sessions']} convs)"
    )
    print(f"Total invoke_subagent calls: {data['total_invocations']} | By type: {data['by_type']}")
    print(
        f"Work subagents (non-browser/non-image): {ws['invocations']} calls | "
        f"default/inherit={ws['default_or_inherit']} ({ws['default_or_inherit_pct']}%) | "
        f"explicit_light={ws['explicit_light']} ({ws['explicit_light_pct']}%) | "
        f"explicit_flagship={ws['explicit_flagship']}"
    )
    print(
        f"Evidence & bloat ({ws['resolved_children']} children): "
        f"wrote_disk={ws['wrote_disk']} ({ws['wrote_disk_pct']}%) | "
        f"hidden_errors={ws['had_hidden_errors']} ({ws['had_hidden_errors_pct']}%) | "
        f"oversized_replies(>=6Kch)={ws['oversized_replies_ge_6k']} (max={ws['max_reply_chars']:,}ch)"
    )
    print(
        f"Cold-start floor (light work children): "
        f"min={ws['light_cold_start_min_input']:,} in | median={ws['light_cold_start_median_input']:,} in"
    )
    bb_leaks = int(ht.get("blackbox_leaks") or 0)
    print(
        f"Hook hygiene in children ({ht['children_checked']}): "
        f"L0_leaks={ht['l0_memory_leaks']} | router_leaks={ht['router_probe_leaks']} | "
        f"blackbox_leaks={bb_leaks} | env_probe={ht['env_probe_injected']}"
    )
    if data["children_tokens_by_family"]:
        print("Child token ledger by model family:")
        for fam, b in sorted(data["children_tokens_by_family"].items()):
            print(
                f"  - {fam:16s}: n={b['count']:3d} | "
                f"in={b['input_tokens']:10,d} | cache={b['cache_read_tokens']:12,d} | out={b['output_tokens']:8,d}"
            )
    if data["recent_14d_observed_models"]:
        print("Observed models (last 14d):", list(data["recent_14d_observed_models"].keys()))


def _print_session(brain_dir: Path, prefix: str) -> int:
    matches = [
        p.parents[2].name
        for p in brain_dir.glob("*/.system_generated/logs/transcript.jsonl")
        if p.parents[2].name.startswith(prefix)
    ]
    if not matches:
        print(f"No session matching prefix: {prefix}", file=sys.stderr)
        return 1
    cid = matches[0]
    res = _analyze_parent_session(brain_dir, cid)
    if not res:
        print(f"Empty transcript for {cid}", file=sys.stderr)
        return 1
    print(f"=== Session {cid} ===")
    print(
        f"Parent models: {res['parent_models']} | "
        f"invocations={len(res['invocations'])} | workflows={res['workflow_count']} | "
        f"blackbox_injected={res['blackbox_injected']}"
    )
    for idx, child_id in enumerate(res["created_child_ids"]):
        inv = res["child_to_inv"].get(child_id) or {"type_name": "?", "requested_model": "?", "role": ""}
        cinfo = _inspect_child(brain_dir, child_id)
        if cinfo:
            print(
                f"  [{idx+1:02d}] {inv['type_name']:10s} req={inv['requested_model']:22s} -> "
                f"actual={cinfo['primary_model']:28s} | st={cinfo['steps']:3d} | "
                f"in={cinfo['input_tokens']:7,d} out={cinfo['output_tokens']:6,d} | "
                f"err={int(cinfo['had_errors'])} disk={len(cinfo['written_files'])} "
                f"reply={cinfo['max_reply_chars']:5d}ch | {inv['role']}"
            )
        else:
            print(
                f"  [{idx+1:02d}] {inv['type_name']:10s} req={inv['requested_model']:22s} | {inv['role']}"
            )
    return 0


def _print_compare(base: Dict[str, Any], post: Dict[str, Any]) -> None:
    _print_summary(base, "BEFORE (Baseline)")
    print()
    _print_summary(post, "AFTER (Post-Baseline)")
    bw = base["work_subagents"]
    pw = post["work_subagents"]
    print("\n=== Delta (After - Before) ===")
    print(
        f"Work default/inherit % : {bw['default_or_inherit_pct']}% -> {pw['default_or_inherit_pct']}% "
        f"({pw['default_or_inherit_pct'] - bw['default_or_inherit_pct']:+.1f} pp)"
    )
    print(
        f"Work explicit light %  : {bw['explicit_light_pct']}% -> {pw['explicit_light_pct']}% "
        f"({pw['explicit_light_pct'] - bw['explicit_light_pct']:+.1f} pp)"
    )
    print(
        f"Disk artifact rate %   : {bw['wrote_disk_pct']}% -> {pw['wrote_disk_pct']}% "
        f"({pw['wrote_disk_pct'] - bw['wrote_disk_pct']:+.1f} pp)"
    )
    print(
        f"Oversized replies >=6K : {bw['oversized_replies_ge_6k']} -> {pw['oversized_replies_ge_6k']}"
    )
    print(
        f"Blackbox active convs  : {base['blackbox_active_sessions']} -> {post['blackbox_active_sessions']}"
    )


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="Read-only AGY subagent telemetry auditor.")
    parser.add_argument("--brain-dir", default=str(DEFAULT_BRAIN_DIR), help="AGY brain directory")
    parser.add_argument("--save-baseline", metavar="PATH", help="Save aggregate baseline JSON")
    parser.add_argument("--compare", metavar="PATH", help="Compare sessions after baseline JSON")
    parser.add_argument("--save-compare", metavar="PATH", help="Save aggregate before/after comparison JSON (with --compare)")
    parser.add_argument("--session", metavar="UUID", help="Inspect one parent conversation")
    parser.add_argument("--days", type=int, default=0, help="Only include sessions from last N days")
    parser.add_argument("--since", default="", help="ISO timestamp lower bound (UTC)")
    args = parser.parse_args()

    brain_dir = Path(args.brain_dir)
    if not brain_dir.is_dir():
        print(f"Brain dir not found: {brain_dir}", file=sys.stderr)
        return 1

    if args.session:
        return _print_session(brain_dir, args.session)

    if args.compare:
        base_path = Path(args.compare)
        base = json.loads(base_path.read_text(encoding="utf-8"))
        cutoff = _parse_iso(str(base.get("generated_at") or ""))
        post = _aggregate(brain_dir, since=cutoff)
        _print_compare(base, post)
        if args.save_compare:
            bw = base["work_subagents"]
            pw = post["work_subagents"]
            compare_payload = {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "cutoff_utc": base.get("generated_at"),
                "before": base,
                "after": post,
                "delta": {
                    "work_default_or_inherit_pp": round(pw["default_or_inherit_pct"] - bw["default_or_inherit_pct"], 1),
                    "work_explicit_light_pp": round(pw["explicit_light_pct"] - bw["explicit_light_pct"], 1),
                    "disk_artifact_rate_pp": round(pw["wrote_disk_pct"] - bw["wrote_disk_pct"], 1),
                    "oversized_replies_ge_6k_delta": pw["oversized_replies_ge_6k"] - bw["oversized_replies_ge_6k"],
                    "blackbox_active_sessions_delta": post["blackbox_active_sessions"] - base["blackbox_active_sessions"],
                },
            }
            out_path = Path(args.save_compare)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(compare_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"\nComparison saved to: {out_path}")
        return 0

    since: Optional[datetime] = None
    if args.since:
        since = _parse_iso(args.since)
    elif args.days > 0:
        since = datetime.now(timezone.utc) - timedelta(days=args.days)

    data = _aggregate(brain_dir, since=since)
    _print_summary(data)

    if args.save_baseline:
        out_path = Path(args.save_baseline)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nBaseline saved to: {out_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
