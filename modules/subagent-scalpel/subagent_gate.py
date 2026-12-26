#!/usr/bin/env python3
"""Zero-dependency PreToolUse gate for `invoke_subagent` (Subagent Scalpel).

Enforces minimal, high-leverage physical guardrails driven by `model_policy.json`
without micromanaging task judgment:
  1. Hard-block banned models (`decision: "deny"`, e.g. `Gemini Carbon*` quota bug).
  2. Require explicit `Model` on work subagents (`self`, `research`, custom) so the
     orchestrator never silently defaults to 86% flagship `inherit`.
  3. Wallet guardrail (`decision: "ask"`): prompt the user once concurrent T2/T3
     flagship fan-out reaches `flagship_concurrent_ask_threshold` (default 3) in a
     burst, while letting T0/T1 light/MoE subagents auto-run silently (`{}`).
  4. Read-only reverse-pollution guardrail (`decision: "ask"`): warn when launching
     >=3 concurrent uncapped `research` subagents that cannot write to disk.

Specialized non-work subagents (`browser`, `image-generator`) pass through after
the banned-model check.

Usage (AGY PreToolUse hook, matcher: "invoke_subagent"):
  python subagent_gate.py --harness agy

Offline simulation:
  python subagent_gate.py --harness agy --inspect-args '{"TypeName":"self","Role":"Sync","Model":"Gemini Carbon (High)"}'
"""

import argparse
import fnmatch
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

NON_WORK_TYPES = {"browser", "image-generator"}
BURST_WINDOW_SECONDS = 90.0
BURST_STEP_SPAN = 12
CONCISE_HINTS = (
    "concise",
    "brief",
    "summary only",
    "<= 15",
    "<=15",
    "<= 500",
    "<=500",
    "max ",
    "bullets",
    "short ",
    "不超过",
    "精简",
    "摘要",
    "落盘",
    "write to",
)

DEFAULT_POLICY_CANDIDATES = (
    Path(__file__).resolve().parent / "model_policy.json",
    Path.home() / ".gemini" / "config" / "subagent-scalpel" / "model_policy.json",
    Path(__file__).resolve().parent / "model_policy.example.json",
)


def _resolve_policy_path(explicit_path: str = "") -> Optional[Path]:
    if explicit_path:
        p = Path(explicit_path)
        return p if p.is_file() else None
    env_p = os.environ.get("HARNESS_MODEL_POLICY", "").strip()
    if env_p:
        p = Path(env_p)
        if p.is_file():
            return p
    for cand in DEFAULT_POLICY_CANDIDATES:
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    return None


def _load_policy(explicit_path: str = "") -> Dict[str, Any]:
    p = _resolve_policy_path(explicit_path)
    if p is None:
        return {}
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _state_file_path(data: Dict[str, Any]) -> Path:
    art_dir = str(data.get("artifactDirectoryPath") or "").strip()
    if art_dir:
        return Path(art_dir) / "scratch" / ".subagent_gate_state.json"
    return Path(tempfile.gettempdir()) / "reflex-harness-subagent-gate-state.json"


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


def _matches_any(value: str, patterns: List[str]) -> Optional[str]:
    val_l = value.strip().lower()
    if not val_l:
        return None
    for pat in patterns:
        p_str = str(pat or "").strip()
        if not p_str:
            continue
        if fnmatch.fnmatchcase(val_l, p_str.lower()):
            return p_str
    return None


def _find_banned(model: str, hcfg: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    val_l = model.strip().lower()
    if not val_l:
        return None
    for entry in hcfg.get("banned") or []:
        if isinstance(entry, dict):
            pat = str(entry.get("pattern") or "").strip()
            reason = str(entry.get("reason") or "blocked by user policy").strip()
        else:
            pat = str(entry or "").strip()
            reason = "blocked by user policy"
        if pat and fnmatch.fnmatchcase(val_l, pat.lower()):
            return pat, reason
    return None


def _tier_summary(hcfg: Dict[str, Any]) -> str:
    tiers = hcfg.get("tiers") if isinstance(hcfg.get("tiers"), dict) else {}
    parts: List[str] = []
    for k, v in tiers.items():
        if isinstance(v, dict) and v.get("model"):
            parts.append(f"{k}=`{v['model']}`")
    return ", ".join(parts)


def _record_and_count_burst(
    data: Dict[str, Any],
    bucket: str,
    step_idx: int,
    now_ts: float,
    role: str,
    model: str,
) -> int:
    conv_id = str(data.get("conversationId") or data.get("sessionId") or "default")
    st_path = _state_file_path(data)
    state = _load_state(st_path)
    crec = state.get(conv_id)
    if not isinstance(crec, dict):
        crec = {}
    items = crec.get(bucket)
    if not isinstance(items, list):
        items = []

    kept: List[Dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        prev_ts = float(it.get("ts") or 0.0)
        prev_step = int(it.get("step") or -999)
        within_time = (now_ts - prev_ts) <= BURST_WINDOW_SECONDS
        within_step = (step_idx < 0 or prev_step < 0) or abs(step_idx - prev_step) <= BURST_STEP_SPAN
        if within_time and within_step:
            kept.append(it)

    kept.append({"ts": round(now_ts, 3), "step": step_idx, "role": role[:60], "model": model[:60]})
    crec[bucket] = kept[-20:]
    state[conv_id] = crec
    _save_state(st_path, state)
    return len(kept)


def evaluate_tool_call(
    harness: str,
    data: Dict[str, Any],
    policy_path: str = "",
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    tool_call = data.get("toolCall")
    if not isinstance(tool_call, dict):
        return {}
    tname = str(tool_call.get("name") or "").strip().lower()
    if tname and tname != "invoke_subagent":
        return {}

    args = tool_call.get("args")
    if not isinstance(args, dict):
        return {}

    policy = _load_policy(policy_path)
    if not policy:
        return {}

    harnesses = policy.get("harnesses") if isinstance(policy.get("harnesses"), dict) else {}
    hcfg = harnesses.get(harness) if isinstance(harnesses.get(harness), dict) else {}
    guardrails = policy.get("guardrails") if isinstance(policy.get("guardrails"), dict) else {}

    type_name = str(args.get("TypeName") or args.get("type_name") or "").strip()
    role = str(args.get("Role") or args.get("role") or "").strip()
    model = str(args.get("Model") or args.get("model") or "").strip()
    prompt = str(args.get("Prompt") or args.get("prompt") or "")
    step_idx_raw = data.get("stepIdx")
    step_idx = int(step_idx_raw) if isinstance(step_idx_raw, int) and not isinstance(step_idx_raw, bool) else -1
    ts = float(now_ts) if now_ts is not None else time.time()

    # 1. Hard-block banned models across ALL subagent types
    if model:
        hit = _find_banned(model, hcfg)
        if hit:
            pat, reason = hit
            tiers_hint = _tier_summary(hcfg)
            msg = (
                f"Blocked by subagent_gate: Model `{model}` matches banned pattern `{pat}` ({reason}). "
                f"Pick an approved tier instead: {tiers_hint}."
            )
            return {"decision": "deny", "reason": msg}

    # 2. Specialized non-work subagents pass through once verified not banned
    if type_name.lower() in NON_WORK_TYPES:
        return {}

    # 3. Require explicit Model on work subagents (eliminates silent flagship inherit)
    require_explicit = bool(guardrails.get("require_explicit_model", True))
    if require_explicit and not model:
        tiers_hint = _tier_summary(hcfg)
        msg = (
            "Blocked by subagent_gate: `Model` was omitted on a work subagent. "
            f"Explicitly select a tier from model_policy.json ({tiers_hint}) rather than defaulting to inherit."
        )
        return {"decision": "deny", "reason": msg}

    # 4. Concurrent flagship burst wallet guardrail -> native AGY `ask`
    flagship_pats = [str(x) for x in (hcfg.get("flagship_patterns") or [])]
    ask_thresh = int(guardrails.get("flagship_concurrent_ask_threshold") or 3)
    if model and ask_thresh > 0 and _matches_any(model, flagship_pats):
        burst_n = _record_and_count_burst(data, "flagship_burst", step_idx, ts, role, model)
        if burst_n >= ask_thresh:
            t1_model = (
                (hcfg.get("tiers") or {}).get("T1_moe_scout", {}).get("model")
                or "T1_moe_scout"
            )
            return {
                "decision": "ask",
                "reason": (
                    f"Wallet guardrail: concurrent flagship subagent #{burst_n} in this burst "
                    f"(Role=`{role or type_name}`, Model=`{model}`). Approve parallel flagship run, "
                    f"or deny to downgrade non-critical slices to `{t1_model}` / `run_workflow`."
                ),
            }

    # 5. Read-only `research` batch reverse-pollution guardrail -> native AGY `ask`
    ro_thresh = int(guardrails.get("readonly_batch_ask_threshold") or 3)
    if type_name.lower() == "research" and ro_thresh > 0:
        prompt_l = prompt.lower()
        has_cap = any(h in prompt_l for h in CONCISE_HINTS)
        if not has_cap:
            ro_n = _record_and_count_burst(data, "readonly_burst", step_idx, ts, role, model)
            if ro_n >= ro_thresh:
                return {
                    "decision": "ask",
                    "reason": (
                        f"Reverse-pollution guardrail: uncapped read-only `research` subagent #{ro_n} "
                        f"(Role=`{role}`). Read-only workers cannot write disk artifacts and often dump "
                        "10K-20K chars back into main context. Approve, or use a narrow-write `self` worker "
                        "writing `scratch/subagents/<slug>.md` with a <=15-line reply."
                    ),
                }

    return {}


def main() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--harness", default="agy", choices=["agy", "codex", "claude-code", "pi"])
    parser.add_argument("--policy", default="", help="Optional path to model_policy.json")
    parser.add_argument("--inspect-args", default="", help="Simulate PreToolUse with JSON args object")
    args, _ = parser.parse_known_args()

    if args.inspect_args:
        sim_args = json.loads(args.inspect_args)
        payload = {
            "conversationId": "inspect-sim",
            "stepIdx": 10,
            "toolCall": {"name": "invoke_subagent", "args": sim_args},
        }
        res = evaluate_tool_call(args.harness, payload, policy_path=args.policy)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    try:
        raw = sys.stdin.read()
        data: Dict[str, Any] = json.loads(raw) if raw.strip() else {}
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}

    try:
        out = evaluate_tool_call(args.harness, data, policy_path=args.policy)
    except Exception:
        out = {}

    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
