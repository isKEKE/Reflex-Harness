#!/usr/bin/env python3
"""Zero-dependency Subagent Blackbox epistemic receipt & Context Rot pressure hook.

Watches AGY `PreInvocation` calls via a <2 ms raw-byte fast path with zero LLM
token spend and zero semantic guessing:

  1. Subagent Blackbox Epistemic Receipt (`<subagent_blackbox_index>`):
     Whenever one or more child subagents send replies back to the main session
     (`sender=<child-uuid>`), scans each child's local `transcript.jsonl` on disk
     and injects a compact (~50-75 tokens/child) objective receipt containing:
       - Actual resolved model(s), step count, and token spend (input / cache / out)
       - Grounding coverage: files read, media inspected, commands run, files written
       - Objective red flags (hidden tool/command errors with exact step indices,
         zero-grounding replies, light/MoE replies with no disk artifact, or
         oversized >=6K-char replies)
       - Ready-to-use `rg -n` drill-down path to the child's full transcript
     Closes the "lost intermediate evidence & half-truth contamination" gap by
     exposing objective execution coverage alongside the subagent's prose reply.

  2. Context Rot Offload Signal (`<context_pressure_signal>`):
     Once per compaction epoch when the main session crosses `context_rot_offload_tokens`
     (default 260K, below compaction_unblind's 440K pre-compact runway warning),
     injects a 1-line factual signal nudging bulky reads/builds to T0/T1 subagents.

Usage (AGY PreInvocation hook):
  python subagent_blackbox.py --harness agy --event PreInvocation

Offline inspection on a real parent transcript:
  python subagent_blackbox.py --inspect <path/to/parent/transcript.jsonl>
"""

import argparse
import json
import os
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

BLACKBOX_TAG = "<subagent_blackbox_index>"
PRESSURE_TAG = "<context_pressure_signal>"
BROWSER_CKPT_MARKER = "# Browser Session Checkpoint"

DEFAULT_CONTEXT_ROT_TOKENS = 260_000
PRE_COMPACT_CEILING_TOKENS = 440_000
TAIL_SCAN_BYTES = 131_072
MAX_CHILDREN_PER_BATCH = 8
MAX_SAMPLE_FILES = 4
MAX_ERROR_STEPS = 5
BLOAT_REPLY_CHARS = 6000

CREATED_SUBAGENT_RE = re.compile(
    r'Created the following subagent:\s*\{[^}]*?"conversationId"\s*:\s*"([0-9a-f-]{36})"',
    re.IGNORECASE | re.DOTALL,
)
SENDER_UUID_RE = re.compile(
    r"sender=([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:\s|$)",
    re.IGNORECASE,
)

READ_TOOLS = {"read_file", "view_file"}
EDIT_TOOLS = {
    "write_file",
    "write_to_file",
    "edit_file",
    "replace_file_content",
    "multi_replace_file_content",
}
MEDIA_EXTS = {
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".heic", ".avif",
    ".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v",
    ".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac", ".opus", ".pdf",
}

DEFAULT_POLICY_CANDIDATES = (
    Path(__file__).resolve().parent / "model_policy.json",
    Path.home() / ".gemini" / "config" / "subagent-scalpel" / "model_policy.json",
    Path(__file__).resolve().parent / "model_policy.example.json",
)


def _decode_arg_str(val: Any) -> str:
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


def _load_context_rot_threshold(policy_path: str = "") -> int:
    candidates: List[Path] = []
    if policy_path:
        candidates.append(Path(policy_path))
    env_p = os.environ.get("HARNESS_MODEL_POLICY", "").strip()
    if env_p:
        candidates.append(Path(env_p))
    candidates.extend(DEFAULT_POLICY_CANDIDATES)
    for p in candidates:
        try:
            if p.is_file():
                obj = json.loads(p.read_text(encoding="utf-8"))
                val = (obj.get("guardrails") or {}).get("context_rot_offload_tokens")
                if isinstance(val, int) and val > 0:
                    return val
                break
        except Exception:
            continue
    return DEFAULT_CONTEXT_ROT_TOKENS


def _resolve_compact_transcript(transcript_path: str) -> Optional[Path]:
    if not transcript_path:
        return None
    p = Path(transcript_path)
    if p.name.lower() == "transcript_full.jsonl":
        compact = p.with_name("transcript.jsonl")
        try:
            if compact.is_file():
                return compact
        except OSError:
            pass
    return p if p.is_file() else None


def _infer_brain_dir(parent_transcript: Path) -> Optional[Path]:
    # Standard AGY layout: <brain>/<conv-id>/.system_generated/logs/transcript.jsonl
    try:
        if parent_transcript.parent.name == "logs" and parent_transcript.parents[1].name == ".system_generated":
            return parent_transcript.parents[3]
    except IndexError:
        pass
    fallback = Path.home() / ".gemini" / "antigravity" / "brain"
    return fallback if fallback.is_dir() else None


def _state_file_path(data: Dict[str, Any]) -> Path:
    art_dir = str(data.get("artifactDirectoryPath") or "").strip()
    if art_dir:
        return Path(art_dir) / "scratch" / ".subagent_blackbox_state.json"
    return Path(tempfile.gettempdir()) / "reflex-harness-subagent-blackbox-state.json"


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
        if len(state) > 120:
            keys = list(state.keys())[-120:]
            state = {k: state[k] for k in keys}
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _fmt_k(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


def _has_structured_user_input(raw: bytes) -> bool:
    """Return True iff raw transcript JSONL contains a top-level USER_INPUT record.

    Prevents child subagents reading code/logs containing literal `"USER_INPUT"`
    or `<USER_REQUEST>` strings from triggering parent-only blackbox receipts
    or context pressure signals.
    """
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


def _has_injected_pressure_signal(lines: List[bytes]) -> bool:
    """Return True iff any SYSTEM_MESSAGE in lines contains a hook-injected pressure block."""
    tag_bytes = PRESSURE_TAG.encode("utf-8")
    close_tag = "</context_pressure_signal>"
    for ln in lines:
        if tag_bytes not in ln or b'"SYSTEM_MESSAGE"' not in ln:
            continue
        try:
            obj = json.loads(ln.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get("type") == "SYSTEM_MESSAGE":
            content = str(obj.get("content") or "")
            if PRESSURE_TAG in content and close_tag in content:
                prefix = content.split(PRESSURE_TAG, 1)[0]
                if "[Message]" not in prefix:
                    return True
    return False


def _find_epoch_start(lines: List[bytes]) -> Tuple[int, int, bool]:
    """Return (start_line_idx, epoch_id, is_browser_subagent)."""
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
        if BROWSER_CKPT_MARKER in str(obj.get("content") or ""):
            return 0, -2, True
        sv = obj.get("step_index")
        eid = sv if isinstance(sv, int) and not isinstance(sv, bool) else idx
        return idx + 1, eid, False
    return 0, -1, False


def _extract_latest_context_tokens(raw: bytes) -> int:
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


def _collect_parent_role_map(lines: List[bytes]) -> Dict[str, Tuple[str, str]]:
    """Map child_uuid -> (role, type_name), resilient to denied/retried invoke_subagent calls."""
    pending_batch: List[Tuple[str, str]] = []
    role_map: Dict[str, Tuple[str, str]] = {}

    for ln in lines:
        if b"invoke_subagent" in ln and b'"PLANNER_RESPONSE"' in ln:
            try:
                obj = json.loads(ln.decode("utf-8", errors="replace"))
            except Exception:
                continue
            batch: List[Tuple[str, str]] = []
            for tc in obj.get("tool_calls") or []:
                if tc.get("name") == "invoke_subagent":
                    args = tc.get("args") or tc.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except Exception:
                            args = {}
                    if isinstance(args, dict):
                        role = _decode_arg_str(args.get("Role"))
                        tn = _decode_arg_str(args.get("TypeName"))
                        batch.append((role, tn))
            if batch:
                pending_batch = batch
        elif b"Created the following subagent:" in ln:
            try:
                obj = json.loads(ln.decode("utf-8", errors="replace"))
            except Exception:
                continue
            c = str(obj.get("content") or "")
            for m in CREATED_SUBAGENT_RE.finditer(c):
                sub = m.group(1)
                if sub not in role_map and pending_batch:
                    role_map[sub] = pending_batch.pop(0)
    return role_map


def _scan_child_receipt(
    brain_dir: Path,
    child_id: str,
    role: str = "",
    type_name: str = "",
    reply_chars: int = 0,
) -> Optional[Dict[str, Any]]:
    logs_dir = brain_dir / child_id / ".system_generated" / "logs"
    compact_p = logs_dir / "transcript.jsonl"
    full_p = logs_dir / "transcript_full.jsonl"
    scan_p = compact_p if compact_p.is_file() else (full_p if full_p.is_file() else None)
    if scan_p is None:
        return None
    drill_p = full_p if full_p.is_file() else compact_p

    models: Counter = Counter()
    in_tok = 0
    cache_tok = 0
    out_tok = 0
    steps = 0
    reads = 0
    media_reads = 0
    cmds = 0
    read_names: List[str] = []
    seen_reads: Set[str] = set()
    write_names: List[str] = []
    seen_writes: Set[str] = set()
    error_steps: List[int] = []
    browser_steps = 0
    full_reply_chars = reply_chars

    try:
        with scan_p.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                steps += 1
                sidx = obj.get("step_index")
                snum = int(sidx) if isinstance(sidx, int) and not isinstance(sidx, bool) else steps - 1
                rtype = str(obj.get("type") or "")
                status = str(obj.get("status") or "").upper()
                content = str(obj.get("content") or "")

                if rtype == "PLANNER_RESPONSE":
                    if obj.get("model"):
                        models[str(obj["model"])] += 1
                    in_tok += int(obj.get("input_tokens") or 0)
                    cache_tok += int(obj.get("cache_read_tokens") or 0)
                    out_tok += int(obj.get("output_tokens") or 0)
                    for tc in obj.get("tool_calls") or []:
                        nm = str(tc.get("name") or "")
                        args = tc.get("args") or tc.get("arguments") or {}
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except Exception:
                                args = {}
                        if not isinstance(args, dict):
                            args = {}
                        if nm in READ_TOOLS:
                            reads += 1
                            fp = _decode_arg_str(args.get("Path") or args.get("AbsolutePath") or "")
                            if fp:
                                ext = os.path.splitext(fp)[1].lower()
                                if ext in MEDIA_EXTS:
                                    media_reads += 1
                                base = os.path.basename(fp)
                                if base and base not in seen_reads:
                                    seen_reads.add(base)
                                    read_names.append(base)
                        elif nm == "run_command":
                            cmds += 1
                        elif nm in EDIT_TOOLS:
                            fp = _decode_arg_str(args.get("Path") or args.get("TargetFile") or "")
                            if fp:
                                base = os.path.basename(fp)
                                if base and base not in seen_writes:
                                    seen_writes.add(base)
                                    write_names.append(base)
                        elif nm.startswith("browser_") or nm == "open_browser_url":
                            browser_steps += 1
                elif rtype == "GENERIC":
                    if status == "ERROR":
                        if snum not in error_steps:
                            error_steps.append(snum)
                    elif "Command exited with code" in content and "Command exited with code 0" not in content:
                        if snum not in error_steps:
                            error_steps.append(snum)
    except OSError:
        return None

    primary_model = models.most_common(1)[0][0] if models else "unknown"
    flags: List[str] = []
    if error_steps:
        step_list = ",".join(str(x) for x in error_steps[:MAX_ERROR_STEPS])
        extra = f"+{len(error_steps) - MAX_ERROR_STEPS}" if len(error_steps) > MAX_ERROR_STEPS else ""
        flags.append(f"HIDDEN_ERRORS({len(error_steps)}@steps[{step_list}{extra}])")
    if reads == 0 and cmds == 0 and browser_steps == 0 and not write_names:
        flags.append("ZERO_TOOL_GROUNDING")
    low_m = primary_model.lower()
    is_light = any(k in low_m for k in ("helium", "hydrogen", "flash"))
    if is_light and (reads + cmds) >= 6 and not write_names and type_name.lower() != "browser":
        flags.append("LIGHT_MODEL_NO_DISK_ARTIFACT")
    if full_reply_chars >= BLOAT_REPLY_CHARS:
        flags.append(f"BLOAT_REPLY({full_reply_chars}ch)")

    return {
        "child_id": child_id,
        "role": role or child_id[:8],
        "type_name": type_name or "subagent",
        "model": primary_model,
        "steps": steps,
        "input_tokens": in_tok,
        "cache_read_tokens": cache_tok,
        "output_tokens": out_tok,
        "reads": reads,
        "media_reads": media_reads,
        "cmds": cmds,
        "read_names": read_names,
        "write_names": write_names,
        "error_steps": error_steps,
        "flags": flags,
        "drill_path": str(drill_p),
    }


def _format_blackbox_block(receipts: List[Dict[str, Any]]) -> str:
    lines: List[str] = [
        BLACKBOX_TAG,
        "Objective execution receipts for newly returned subagents (zero-token local audit; spot-check flagged or load-bearing claims via `rg -n` on drill path):",
    ]
    for r in receipts:
        head = (
            f"- [{r['child_id'][:8]}] {r['role']} | model={r['model']} | "
            f"steps={r['steps']} | tok(in={_fmt_k(r['input_tokens'])}, cache={_fmt_k(r['cache_read_tokens'])}, out={_fmt_k(r['output_tokens'])})"
        )
        cov_parts: List[str] = []
        if r["reads"] > 0:
            sample = ", ".join(r["read_names"][:MAX_SAMPLE_FILES])
            more = f"+{len(r['read_names']) - MAX_SAMPLE_FILES}" if len(r["read_names"]) > MAX_SAMPLE_FILES else ""
            media_s = f", media={r['media_reads']}" if r["media_reads"] > 0 else ""
            cov_parts.append(f"reads={r['reads']}{media_s} ({sample}{more})" if sample else f"reads={r['reads']}{media_s}")
        else:
            cov_parts.append("reads=0")
        cov_parts.append(f"cmds={r['cmds']}")
        if r["write_names"]:
            w_sample = ", ".join(r["write_names"][:MAX_SAMPLE_FILES])
            w_more = f"+{len(r['write_names']) - MAX_SAMPLE_FILES}" if len(r["write_names"]) > MAX_SAMPLE_FILES else ""
            cov_parts.append(f"writes={len(r['write_names'])} ({w_sample}{w_more})")
        else:
            cov_parts.append("writes=0")

        flag_s = " | FLAGS: " + ", ".join(r["flags"]) if r["flags"] else " | flags=clean"
        lines.append(head)
        lines.append(f"  coverage: {'; '.join(cov_parts)}{flag_s}")
        lines.append(f"  drill: `{r['drill_path']}`")

    lines.append("</subagent_blackbox_index>")
    return "\n".join(lines)


def _find_new_child_replies(
    lines: List[bytes],
    start_idx: int,
    parent_cid: str,
    already_indexed: Dict[str, int],
) -> List[Tuple[str, int, int]]:
    """Return list of (child_id, reply_step_index, reply_content_len) not yet indexed."""
    latest_by_child: Dict[str, Tuple[int, int]] = {}
    order: List[str] = []

    for idx in range(start_idx, len(lines)):
        ln = lines[idx]
        if b"sender=" not in ln or b'"SYSTEM_MESSAGE"' not in ln:
            continue
        try:
            obj = json.loads(ln.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if not isinstance(obj, dict) or obj.get("type") != "SYSTEM_MESSAGE":
            continue
        content = str(obj.get("content") or "")
        m = SENDER_UUID_RE.search(content)
        if not m:
            continue
        child_id = m.group(1)
        if parent_cid and child_id.lower() == parent_cid.lower():
            continue
        sv = obj.get("step_index")
        snum = sv if isinstance(sv, int) and not isinstance(sv, bool) else idx
        if child_id not in latest_by_child:
            order.append(child_id)
        latest_by_child[child_id] = (snum, len(content))

    new_items: List[Tuple[str, int, int]] = []
    for cid in order:
        snum, clen = latest_by_child[cid]
        prev_snum = already_indexed.get(cid, -1)
        if snum > prev_snum:
            new_items.append((cid, snum, clen))
    return new_items[-MAX_CHILDREN_PER_BATCH:]


def run_hook(
    harness: str,
    event: str,
    data: Dict[str, Any],
    policy_path: str = "",
    brain_dir_override: Optional[Path] = None,
) -> Dict[str, Any]:
    if harness != "agy" or event != "PreInvocation":
        return {}

    transcript_raw = str(data.get("transcriptPath") or data.get("transcript_path") or "")
    tp = _resolve_compact_transcript(transcript_raw)
    if tp is None:
        return {}

    try:
        raw = tp.read_bytes()
    except OSError:
        return {}

    # AGY PreInvocation populates `lastUserInput` strictly for human turns (empty for subagents).
    last_user = str(data.get("lastUserInput") or "").strip()
    has_user = bool(last_user) or _has_structured_user_input(raw)
    if not has_user:
        return {}

    # Ultra-fast exit when no subagent replies AND context cannot be near threshold
    has_sender = b"sender=" in raw
    rot_threshold = _load_context_rot_threshold(policy_path)
    latest_tokens = _extract_latest_context_tokens(raw)
    needs_pressure = rot_threshold <= latest_tokens < PRE_COMPACT_CEILING_TOKENS

    if not has_sender and not needs_pressure:
        return {}

    lines = raw.splitlines()
    start_idx, epoch_id, is_browser = _find_epoch_start(lines)
    if is_browser:
        return {}

    fallback_cid = tp.parents[2].name if len(tp.parents) >= 3 else "default"
    conv_id = str(data.get("conversationId") or data.get("sessionId") or fallback_cid)
    st_path = _state_file_path(data)
    state = _load_state(st_path)
    rec = state.get(conv_id)
    if not isinstance(rec, dict):
        rec = {}

    indexed_map = rec.get("indexed_children")
    if not isinstance(indexed_map, dict):
        indexed_map = {}
    nudged_epochs = rec.get("pressure_epochs")
    if not isinstance(nudged_epochs, list):
        nudged_epochs = []

    inject_steps: List[Dict[str, Any]] = []
    state_dirty = False

    # 1. Subagent blackbox receipts
    if has_sender:
        new_replies = _find_new_child_replies(lines, start_idx, conv_id, indexed_map)
        if new_replies:
            brain_dir = brain_dir_override or _infer_brain_dir(tp)
            role_map = _collect_parent_role_map(lines)
            receipts: List[Dict[str, Any]] = []
            for child_id, reply_step, reply_len in new_replies:
                indexed_map[child_id] = reply_step
                state_dirty = True
                if brain_dir is None:
                    continue
                role, tn = role_map.get(child_id, ("", ""))
                rcpt = _scan_child_receipt(brain_dir, child_id, role=role, type_name=tn, reply_chars=reply_len)
                if rcpt is not None:
                    receipts.append(rcpt)
            if receipts:
                block = _format_blackbox_block(receipts)
                inject_steps.append({"systemMessage": {"systemMessage": block}})

    # 2. 260K Context Rot offload signal (once per compaction epoch)
    if needs_pressure and epoch_id not in nudged_epochs:
        if not _has_injected_pressure_signal(lines[start_idx:]):
            msg = (
                f"{PRESSURE_TAG}\n"
                f"Main context reached ~{latest_tokens // 1000}K/512K (Context Rot zone). "
                "Prefer offloading bulky reads, logs, and independent builds to T0/T1 subagents to keep main runway clean.\n"
                "</context_pressure_signal>"
            )
            inject_steps.append({"systemMessage": {"systemMessage": msg}})
        nudged_epochs.append(epoch_id)
        rec["pressure_epochs"] = nudged_epochs[-12:]
        state_dirty = True

    if state_dirty:
        rec["indexed_children"] = indexed_map
        state[conv_id] = rec
        _save_state(st_path, state)

    if not inject_steps:
        return {}
    return {"injectSteps": inject_steps}


def inspect_parent_transcript(
    transcript_path: str,
    brain_dir_override: Optional[Path] = None,
) -> Dict[str, Any]:
    """Read-only offline inspection helper for auditing receipts on a real parent transcript."""
    tp = _resolve_compact_transcript(transcript_path)
    if tp is None:
        return {"error": f"Transcript not found: {transcript_path}"}
    raw = tp.read_bytes()
    lines = raw.splitlines()
    start_idx, epoch_id, is_browser = _find_epoch_start(lines)
    parent_cid = tp.parents[2].name if len(tp.parents) >= 3 else ""
    replies = _find_new_child_replies(lines, start_idx, parent_cid, {})
    brain_dir = brain_dir_override or _infer_brain_dir(tp)
    role_map = _collect_parent_role_map(lines)
    receipts: List[Dict[str, Any]] = []
    for child_id, _, reply_len in replies:
        if brain_dir is None:
            continue
        role, tn = role_map.get(child_id, ("", ""))
        rcpt = _scan_child_receipt(brain_dir, child_id, role=role, type_name=tn, reply_chars=reply_len)
        if rcpt is not None:
            receipts.append(rcpt)
    block = _format_blackbox_block(receipts) if receipts else ""
    return {
        "epoch_id": epoch_id,
        "is_browser": is_browser,
        "latest_tokens": _extract_latest_context_tokens(raw),
        "children_found": len(receipts),
        "block": block,
        "est_tokens": len(block) // 4 if block else 0,
    }


def main() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--harness", default="agy", choices=["agy", "codex", "claude-code", "pi"])
    parser.add_argument("--event", default="", help="Lifecycle event: PreInvocation")
    parser.add_argument("--policy", default="", help="Optional path to model_policy.json")
    parser.add_argument("--inspect", default="", help="Offline inspect a parent transcript.jsonl")
    args, _ = parser.parse_known_args()

    if args.inspect:
        res = inspect_parent_transcript(args.inspect)
        print(
            f"# epoch={res.get('epoch_id')} | latest_tokens={res.get('latest_tokens', 0):,} | "
            f"children={res.get('children_found', 0)} | ~{res.get('est_tokens', 0)} tokens"
        )
        if res.get("block"):
            print(res["block"])
        return

    try:
        raw = sys.stdin.read()
        data: Dict[str, Any] = json.loads(raw) if raw.strip() else {}
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}

    event = str(args.event or data.get("hookEventName") or "PreInvocation")
    try:
        out = run_hook(args.harness, event, data, policy_path=args.policy)
    except Exception:
        out = {}

    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
