#!/usr/bin/env python3
"""Read-only Antigravity (AGY) telemetry auditor for empirical harness tuning.

Mines local AGY transcripts under ~/.gemini/antigravity/brain/*/logs/transcript*.jsonl
to measure real-world efficiency, environment friction, CLI adoption, context bloat,
and anti-inertia guard metrics (tools per user turn & cache hit rate).

Modes:
  --save-baseline <path>   Freeze aggregate baseline snapshot JSON
  --compare <path>         Compare post-cutoff sessions against a saved baseline
  --session <uuid>         Deep-dive one conversation + all its spawned subagents
  (default)                Print aggregate summary across all local sessions
"""

import argparse
import glob
import json
import os
import re
import statistics
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_BRAIN_DIR = Path.home() / ".gemini" / "antigravity" / "brain"
DEFAULT_BASELINE_FILE = Path.cwd() / "baseline_snapshot.json"

CLI_PATTERNS = {
    "rg": re.compile(r"(?:^|[;&|(\s\"'])rg(?:\.exe)?(?:\s|$)"),
    "fd": re.compile(r"(?:^|[;&|(\s\"'])fd(?:\.exe)?(?:\s|$)"),
    "sg": re.compile(r"(?:^|[;&|(\s\"'])(?:sg|ast-grep)(?:\.exe)?\s+-"),
    "jq": re.compile(r"(?:^|[;&|(\s\"'])jq(?:\.exe)?(?:\s|$)"),
    "Select-String": re.compile(r"\bSelect-String\b", re.IGNORECASE),
    "Get-ChildItem": re.compile(r"\bGet-ChildItem\b", re.IGNORECASE),
    "git_bash": re.compile(r"Git[\\/]bin[\\/]bash", re.IGNORECASE),
    "here_string_py": re.compile(r"@'.*?'@\s*\|\s*.*python", re.DOTALL | re.IGNORECASE),
    "py_dash_c": re.compile(r"python(?:3)?(?:\.exe)?\s+-c\b", re.IGNORECASE),
    "uv": re.compile(r"(?:^|[;&|(\s\"'])uv(?:\.exe)?\s"),
}

UUID_RE = re.compile(
    r'conversationId["\s:=]+([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})',
    re.IGNORECASE,
)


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


def _load_transcript(brain_dir: Path, cid: str, prefer_full: bool = False) -> List[Dict[str, Any]]:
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


def _analyze_single(brain_dir: Path, cid: str, prefer_full: bool = True) -> Optional[Dict[str, Any]]:
    recs = _load_transcript(brain_dir, cid, prefer_full=prefer_full)
    if not recs:
        return None

    probe_active = False
    models: Counter = Counter()
    user_turns = 0
    planner_turns = 0
    total_tools = 0
    tool_counts: Counter = Counter()
    cli_hits: Counter = Counter()
    reads_total = 0
    reads_sliced = 0
    trunc_46k = 0
    cmds_total = 0
    cmds_failed = 0
    ps_quote_errs = 0
    py_module_errs = 0
    py_ssl_errs = 0
    compactions = 0
    research_subagents = 0
    max_in = 0
    sum_new_in = 0
    sum_cache_in = 0
    sum_out = 0
    child_ids: List[str] = []
    file_reads: Counter = Counter()
    first_ts: Optional[str] = None
    last_ts: Optional[str] = None

    for r in recs:
        ts = r.get("created_at")
        if ts:
            if not first_ts:
                first_ts = ts
            last_ts = ts
        t = str(r.get("type") or "")
        if t == "USER_INPUT":
            user_turns += 1
        elif t == "SYSTEM_MESSAGE":
            if "<local_env_capabilities>" in str(r.get("content") or ""):
                probe_active = True
        elif t == "PLANNER_RESPONSE":
            planner_turns += 1
            if r.get("model"):
                models[str(r["model"])] += 1
            inp = int(r.get("input_tokens") or 0)
            cache = int(r.get("cache_read_tokens") or 0)
            out = int(r.get("output_tokens") or 0)
            tot = inp + cache
            if tot > max_in:
                max_in = tot
            sum_new_in += inp
            sum_cache_in += cache
            sum_out += out
            for tc in r.get("tool_calls") or []:
                total_tools += 1
                nm = str(tc.get("name") or "")
                tool_counts[nm] += 1
                args = tc.get("args") or {}
                if nm == "read_file":
                    reads_total += 1
                    if "StartLine" in args or "EndLine" in args:
                        reads_sliced += 1
                    fp = str(args.get("Path") or "").strip('"').strip("'")
                    if fp:
                        file_reads[os.path.basename(fp)] += 1
                elif nm == "run_command":
                    cmds_total += 1
                    cl = str(args.get("CommandLine") or "")
                    for ck, pat in CLI_PATTERNS.items():
                        if pat.search(cl):
                            cli_hits[ck] += 1
                elif nm == "invoke_subagent":
                    tn = str(args.get("TypeName") or "").strip('"')
                    if tn == "research":
                        research_subagents += 1
        elif t == "GENERIC":
            c = str(r.get("content") or "")
            for m in UUID_RE.finditer(c):
                sub = m.group(1)
                if sub != cid and sub not in child_ids:
                    child_ids.append(sub)
            if "truncated at the 46080-byte limit" in c:
                trunc_46k += 1
            if "Command exited with code" in c and "Command exited with code 0" not in c:
                cmds_failed += 1
                if "At line:" in c or "ParserError" in c or "SyntaxError" in c:
                    ps_quote_errs += 1
                if "ModuleNotFoundError" in c:
                    py_module_errs += 1
                if "CERTIFICATE_VERIFY_FAILED" in c or "SSLCertVerificationError" in c:
                    py_ssl_errs += 1
        elif "COMPACT" in t.upper() or "CHECKPOINT" in t.upper():
            compactions += 1

    return {
        "cid": cid,
        "first_ts": first_ts,
        "last_ts": last_ts,
        "models": dict(models),
        "probe_active": probe_active,
        "user_turns": user_turns,
        "planner_turns": planner_turns,
        "total_tools": total_tools,
        "tool_counts": dict(tool_counts),
        "cli_hits": dict(cli_hits),
        "reads_total": reads_total,
        "reads_sliced": reads_sliced,
        "trunc_46k": trunc_46k,
        "cmds_total": cmds_total,
        "cmds_failed": cmds_failed,
        "ps_quote_errs": ps_quote_errs,
        "py_module_errs": py_module_errs,
        "py_ssl_errs": py_ssl_errs,
        "compactions": compactions,
        "research_subagents": research_subagents,
        "max_in": max_in,
        "sum_new_in": sum_new_in,
        "sum_cache_in": sum_cache_in,
        "sum_out": sum_out,
        "child_ids": child_ids,
        "file_reads": dict(file_reads),
    }


def _analyze_aggregate(
    brain_dir: Path,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
) -> Dict[str, Any]:
    files = glob.glob(str(brain_dir / "*" / ".system_generated" / "logs" / "transcript.jsonl"))
    cids = [Path(fp).parents[2].name for fp in files]

    sessions = 0
    probe_injected_sessions = 0
    user_turns = 0
    planner_turns = 0
    total_tool_calls = 0
    total_reads = 0
    reads_with_range = 0
    trunc_46k = 0
    total_cmds = 0
    failed_cmds = 0
    ps_quote_errs = 0
    py_module_errs = 0
    py_ssl_errs = 0
    compactions = 0
    research_subagents = 0
    cli_hits: Counter = Counter({k: 0 for k in CLI_PATTERNS})
    max_ins: List[int] = []

    for cid in cids:
        res = _analyze_single(brain_dir, cid, prefer_full=False)
        if not res:
            continue
        first_dt = _parse_iso(str(res.get("first_ts") or ""))
        if since and (not first_dt or first_dt < since):
            continue
        if until and (not first_dt or first_dt >= until):
            continue

        sessions += 1
        if res["probe_active"]:
            probe_injected_sessions += 1
        user_turns += res["user_turns"]
        planner_turns += res["planner_turns"]
        total_tool_calls += res["total_tools"]
        total_reads += res["reads_total"]
        reads_with_range += res["reads_sliced"]
        trunc_46k += res["trunc_46k"]
        total_cmds += res["cmds_total"]
        failed_cmds += res["cmds_failed"]
        ps_quote_errs += res["ps_quote_errs"]
        py_module_errs += res["py_module_errs"]
        py_ssl_errs += res["py_ssl_errs"]
        compactions += res["compactions"]
        research_subagents += res["research_subagents"]
        cli_hits.update(res["cli_hits"])
        if res["max_in"] > 0:
            max_ins.append(res["max_in"])

    max_ins_sorted = sorted(max_ins)
    p50 = int(statistics.median(max_ins_sorted)) if max_ins_sorted else 0
    p90 = max_ins_sorted[int(0.9 * (len(max_ins_sorted) - 1))] if max_ins_sorted else 0
    over_300k = sum(1 for x in max_ins_sorted if x >= 300_000)

    return {
        "sessions": sessions,
        "probe_injected_sessions": probe_injected_sessions,
        "user_turns": user_turns,
        "planner_turns": planner_turns,
        "total_tool_calls": total_tool_calls,
        "tools_per_user_turn": round(total_tool_calls / max(1, user_turns), 2),
        "total_cmds": total_cmds,
        "failed_cmds": failed_cmds,
        "cmd_fail_pct": round(failed_cmds / max(1, total_cmds) * 100, 1),
        "ps_quote_errs": ps_quote_errs,
        "py_module_errs": py_module_errs,
        "py_ssl_errs": py_ssl_errs,
        "cli_hits": dict(cli_hits),
        "total_reads": total_reads,
        "read_range_pct": round(reads_with_range / max(1, total_reads) * 100, 1),
        "trunc_46k": trunc_46k,
        "ctx_p50": p50,
        "ctx_p90": p90,
        "over_300k_sessions": over_300k,
        "over_300k_pct": round(over_300k / max(1, sessions) * 100, 1),
        "compactions": compactions,
        "research_subagents": research_subagents,
    }


def _print_aggregate(label: str, m: Dict[str, Any]) -> None:
    ch = m["cli_hits"]
    fast = ch.get("rg", 0) + ch.get("fd", 0) + ch.get("sg", 0) + ch.get("jq", 0)
    slow = ch.get("Select-String", 0) + ch.get("Get-ChildItem", 0)
    print(f"=== {label} ===")
    print(f"  Sessions           : {m['sessions']} (probe active: {m['probe_injected_sessions']})")
    print(f"  User turns / Tools : {m['user_turns']} turns, {m['total_tool_calls']} tools ({m['tools_per_user_turn']} tools/user-turn)")
    print(f"  Cmd failure rate   : {m['failed_cmds']}/{m['total_cmds']} ({m['cmd_fail_pct']}%) | PS5 quote={m['ps_quote_errs']}, PyModule={m['py_module_errs']}, PySSL={m['py_ssl_errs']}")
    print(f"  CLI adoption       : fast(rg={ch.get('rg',0)}, fd={ch.get('fd',0)}, sg={ch.get('sg',0)}, jq={ch.get('jq',0)})={fast} vs PS(SS={ch.get('Select-String',0)}, GCI={ch.get('Get-ChildItem',0)})={slow} | GitBash={ch.get('git_bash',0)}")
    print(f"  read_file          : {m['total_reads']} total | sliced={m['read_range_pct']}% | 46KB trunc={m['trunc_46k']}")
    print(f"  Context peaks      : P50={m['ctx_p50']:,} | P90={m['ctx_p90']:,} | >=300K={m['over_300k_sessions']} ({m['over_300k_pct']}%) | compacts={m['compactions']}")
    print(f"  research subagents : {m['research_subagents']}")


def _print_session_tree(brain_dir: Path, cid: str) -> None:
    main = _analyze_single(brain_dir, cid, prefer_full=True)
    if not main:
        print(f"Session not found: {cid}")
        return
    subs = [r for sub_id in main["child_ids"] if (r := _analyze_single(brain_dir, sub_id, prefer_full=True))]
    group = [main] + subs

    print(f"=== SESSION TREE: {cid} (1 main + {len(subs)} subagents) ===")
    for idx, x in enumerate(group):
        tag = "MAIN " if idx == 0 else f"SUB-{idx}"
        cache_pct = x["sum_cache_in"] / max(1, x["sum_cache_in"] + x["sum_new_in"]) * 100
        sliced_pct = x["reads_sliced"] / max(1, x["reads_total"]) * 100
        print(
            f"  [{tag}] {x['cid'][:8]} | probe={str(x['probe_active']):5s} | turns={x['planner_turns']:2d} | "
            f"peak={x['max_in']:7,d} | cache={cache_pct:4.1f}% | out={x['sum_out']:6,d} | "
            f"reads={x['reads_total']:2d}({sliced_pct:4.1f}% sliced) | cmds={x['cmds_total']:2d}({x['cmds_failed']} nz)"
        )

    tot_new = sum(x["sum_new_in"] for x in group)
    tot_cache = sum(x["sum_cache_in"] for x in group)
    tot_out = sum(x["sum_out"] for x in group)
    tot_cmds = sum(x["cmds_total"] for x in group)
    tot_fail = sum(x["cmds_failed"] for x in group)
    tot_ps = sum(x["ps_quote_errs"] for x in group)
    tot_mod = sum(x["py_module_errs"] for x in group)
    tot_ssl = sum(x["py_ssl_errs"] for x in group)
    agg_cli: Counter = Counter()
    agg_files: Counter = Counter()
    for x in group:
        agg_cli.update(x["cli_hits"])
        agg_files.update(x["file_reads"])

    print(f"\n  Aggregate tokens   : new_in={tot_new:,} | cache={tot_cache:,} ({tot_cache/max(1,tot_new+tot_cache)*100:.1f}%) | out={tot_out:,}")
    print(f"  Aggregate commands : {tot_cmds} total | nonzero={tot_fail} | env_errs(PS5={tot_ps}, PyMod={tot_mod}, PySSL={tot_ssl})")
    print(f"  Aggregate CLI hits : {dict(agg_cli)}")
    print(f"  Most re-read files : {agg_files.most_common(8)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only AGY transcript telemetry auditor.")
    parser.add_argument("--brain-dir", type=Path, default=DEFAULT_BRAIN_DIR, help="Path to AGY brain directory")
    parser.add_argument("--save-baseline", nargs="?", const=str(DEFAULT_BASELINE_FILE), help="Freeze pre-change baseline JSON")
    parser.add_argument("--compare", nargs="?", const=str(DEFAULT_BASELINE_FILE), help="Compare post-cutoff sessions vs baseline JSON")
    parser.add_argument("--save-compare", metavar="PATH", help="Save aggregate before/after comparison JSON (with --compare)")
    parser.add_argument("--session", help="Deep-dive a single conversation UUID and its spawned subagents")
    args = parser.parse_args()

    if args.session:
        _print_session_tree(args.brain_dir, args.session)
        return

    if args.save_baseline:
        out_path = Path(args.save_baseline)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        cutoff = datetime.now(timezone.utc).isoformat()
        metrics = _analyze_aggregate(args.brain_dir)
        out_path.write_text(json.dumps({"cutoff_utc": cutoff, "baseline": metrics}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Saved baseline to {out_path} (cutoff_utc={cutoff})")
        _print_aggregate("BASELINE", metrics)
        return

    if args.compare:
        in_path = Path(args.compare)
        if not in_path.is_file():
            print(f"Baseline file not found: {in_path}")
            return
        saved = json.loads(in_path.read_text(encoding="utf-8"))
        cutoff = _parse_iso(saved["cutoff_utc"])
        after = _analyze_aggregate(args.brain_dir, since=cutoff)
        _print_aggregate(f"BEFORE ({saved['cutoff_utc'][:16]} UTC)", saved["baseline"])
        print()
        _print_aggregate(f"AFTER  (since {saved['cutoff_utc'][:16]} UTC)", after)
        if args.save_compare:
            out_path = Path(args.save_compare)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            before = saved["baseline"]
            payload = {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "cutoff_utc": saved["cutoff_utc"],
                "before": before,
                "after": after,
                "delta": {
                    "tools_per_user_turn": round(after["tools_per_user_turn"] - before["tools_per_user_turn"], 2),
                    "cmd_fail_pp": round(after["cmd_fail_pct"] - before["cmd_fail_pct"], 1),
                    "ctx_p90_delta": after["ctx_p90"] - before["ctx_p90"],
                    "over_300k_pp": round(after["over_300k_pct"] - before["over_300k_pct"], 1),
                },
            }
            out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print(f"\nSaved comparison to {out_path}")
        return

    _print_aggregate("ALL SESSIONS", _analyze_aggregate(args.brain_dir))


if __name__ == "__main__":
    main()
