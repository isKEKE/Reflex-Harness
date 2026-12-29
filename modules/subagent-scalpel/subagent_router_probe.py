#!/usr/bin/env python3
"""Zero-dependency Subagent Scalpel model routing & dispatch reflex probe.

Decouples stable subagent dispatch logic (T0-T3 semantic capability tiers,
auto-dispatch triggers, concurrency ladder, and load-bearing spot-check rules)
from volatile harness-specific model + reasoning-effort strings stored in
`model_policy.json`.

Design properties (aligned with Reflex-Harness):
  - Zero subagent leakage on AGY: `SessionStart` returns `{}`; injection runs on
    `PreInvocation` strictly when a human `lastUserInput` (or `USER_INPUT` step)
    exists, once on Epoch 0 and once after each main-session `CHECKPOINT`
    compaction (ignoring `# Browser Session Checkpoint`).
  - Explicit user-authorized model+effort catalog: unlocks exact AGY
    `invoke_subagent` `Model` values (e.g., `Gemini Helium (Low/Medium/High)`,
    `Gemini Neon (High/XHigh)`) while surfacing active `banned` models.
  - Passive zero-token model drift alert: on Turn 1, if `modelName` (or the
    current session's latest `PLANNER_RESPONSE` model) is not in
    `known_observed_models`, emits a 1-line `metadata.user_markdown` note
    (`systemMessage: ""`, 0 model tokens) without auto-switching tiers.
  - Byte-for-byte deterministic LF output (no volatile timestamps in model text)
    to preserve KV Prefix Cache hit rates.
  - Multi-harness ready (`--harness agy|codex|claude-code|pi`).

Usage (AGY PreInvocation hook):
  python subagent_router_probe.py --harness agy --event PreInvocation

Offline inspection:
  python subagent_router_probe.py --harness agy --inspect [--policy path/to/model_policy.json]
"""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROUTING_TAG = "<subagent_model_routing>"
BROWSER_CKPT_MARKER = "# Browser Session Checkpoint"
TAIL_SCAN_BYTES = 65_536

DEFAULT_POLICY_CANDIDATES = (
    Path(__file__).resolve().parent / "model_policy.json",
    Path.home() / ".gemini" / "config" / "subagent-scalpel" / "model_policy.json",
    Path(__file__).resolve().parent / "model_policy.example.json",
)


def resolve_policy_path(explicit_path: str = "") -> Optional[Path]:
    """Locate active model_policy.json in deterministic precedence order."""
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


def load_policy(explicit_path: str = "") -> Tuple[Dict[str, Any], Optional[Path]]:
    p = resolve_policy_path(explicit_path)
    if p is None:
        return {}, None
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(obj, dict):
            return obj, p
    except Exception:
        pass
    return {}, p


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


def _state_file_path(data: Dict[str, Any]) -> Path:
    art_dir = str(data.get("artifactDirectoryPath") or "").strip()
    if art_dir:
        return Path(art_dir) / "scratch" / ".subagent_router_state.json"
    return Path(tempfile.gettempdir()) / "reflex-harness-subagent-router-state.json"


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


def _has_structured_user_input(raw: bytes) -> bool:
    """Return True iff raw transcript JSONL contains a top-level USER_INPUT record.

    Uses a fast raw-byte pre-check followed by exact JSON record type validation
    so literal occurrences of `"USER_INPUT"` or `<USER_REQUEST>` inside GENERIC
    tool outputs or PLANNER_RESPONSE tool arguments never misclassify a child
    subagent as a human main session.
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


def _has_injected_routing_message(lines: List[bytes]) -> bool:
    """Return True iff any SYSTEM_MESSAGE record in lines contains a hook-injected routing block."""
    tag_bytes = ROUTING_TAG.encode("utf-8")
    close_tag = "</subagent_model_routing>"
    for ln in lines:
        if tag_bytes not in ln or b'"SYSTEM_MESSAGE"' not in ln:
            continue
        try:
            obj = json.loads(ln.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get("type") == "SYSTEM_MESSAGE":
            content = str(obj.get("content") or "")
            if ROUTING_TAG in content and close_tag in content:
                prefix = content.split(ROUTING_TAG, 1)[0]
                if "[Message]" not in prefix:
                    return True
    return False


def _inspect_epoch_and_presence(raw: bytes) -> Tuple[int, bool, bool, str]:
    """Return (epoch_id, already_injected_in_epoch, has_user_input, latest_model).

    epoch_id is -1 before any main CHECKPOINT, or the step_index of the latest
    main-session CHECKPOINT (ignoring `# Browser Session Checkpoint`).
    """
    has_user = _has_structured_user_input(raw)
    tag_bytes = ROUTING_TAG.encode("utf-8")

    # Extract latest observed concrete model from tail (for passive drift detection)
    latest_model = ""
    if b'"PLANNER_RESPONSE"' in raw:
        tail = raw[-TAIL_SCAN_BYTES:] if len(raw) > TAIL_SCAN_BYTES else raw
        for ln in reversed(tail.splitlines()):
            if b'"PLANNER_RESPONSE"' not in ln or b'"model"' not in ln:
                continue
            try:
                obj = json.loads(ln.decode("utf-8", errors="replace"))
            except Exception:
                continue
            if isinstance(obj, dict) and obj.get("type") == "PLANNER_RESPONSE":
                m = str(obj.get("model") or "").strip()
                if m:
                    latest_model = m
                    break

    if b'"CHECKPOINT"' not in raw:
        # Epoch 0 fast path
        if tag_bytes not in raw:
            return -1, False, has_user, latest_model
        return -1, _has_injected_routing_message(raw.splitlines()), has_user, latest_model

    lines = raw.splitlines()
    last_ckpt_idx: Optional[int] = None
    last_ckpt_step: int = -1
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
            if last_ckpt_idx is None:
                # Active browser subagent checkpoint: never inject routing into browser subagents
                return -2, True, False, latest_model
            continue
        last_ckpt_idx = idx
        sv = obj.get("step_index")
        last_ckpt_step = sv if isinstance(sv, int) and not isinstance(sv, bool) else idx
        break

    if last_ckpt_idx is None:
        # Only non-main checkpoints existed
        return -1, _has_injected_routing_message(lines), has_user, latest_model

    if _has_injected_routing_message(lines[last_ckpt_idx + 1 :]):
        return last_ckpt_step, True, has_user, latest_model

    return last_ckpt_step, False, has_user, latest_model


def build_routing_text(policy: Dict[str, Any], harness: str) -> str:
    """Build compact, deterministic, LF-only `<subagent_model_routing>` prompt block."""
    harnesses = policy.get("harnesses") if isinstance(policy.get("harnesses"), dict) else {}
    hcfg = harnesses.get(harness) if isinstance(harnesses.get(harness), dict) else {}
    tiers = hcfg.get("tiers") if isinstance(hcfg.get("tiers"), dict) else {}
    banned = hcfg.get("banned") if isinstance(hcfg.get("banned"), list) else []
    wf_aliases = hcfg.get("workflow_aliases") if isinstance(hcfg.get("workflow_aliases"), dict) else {}
    guardrails = policy.get("guardrails") if isinstance(policy.get("guardrails"), dict) else {}

    ask_thresh = int(guardrails.get("flagship_concurrent_ask_threshold") or 3)
    rot_k = int(guardrails.get("context_rot_offload_tokens") or 260_000) // 1000

    lines: List[str] = [
        ROUTING_TAG,
        f"User-authorized subagent policy (harness={harness}; exact Model+Effort values below are pre-approved):",
    ]

    if tiers:
        lines.append("- Tiers (always pass explicit `Model` on `invoke_subagent`):")
        for tid, spec in tiers.items():
            if not isinstance(spec, dict):
                continue
            m = str(spec.get("model") or "").strip()
            role = str(spec.get("role") or "").strip()
            if m:
                lines.append(f"  - {tid}: `{m}` -- {role}")

    if harness == "agy":
        bdef = str(hcfg.get("browser_default") or "flash").strip()
        wf_note = ", ".join(f"{k}=`{v}`" for k, v in wf_aliases.items()) if wf_aliases else "T0/T1=`flash`, T2=`pro`, T3=`inherit`"
        lines.append(f"- Defaults: `browser`=`{bdef}`; `run_workflow` coarse tiers only ({wf_note}).")

    if banned:
        b_items: List[str] = []
        for entry in banned:
            if isinstance(entry, dict) and entry.get("pattern"):
                pat = str(entry["pattern"]).strip()
                b_items.append(f"`{pat}`")
            elif isinstance(entry, str) and entry.strip():
                b_items.append(f"`{entry.strip()}`")
        if b_items:
            lines.append("- BANNED (hard-blocked): " + ", ".join(b_items))

    lines.extend(
        [
            f"- Auto-dispatch (proactive): trigger on (1) dirty context (>=5 bulky files/logs/media or main >={rot_k}K), (2) >=2 write-disjoint parallel slices, (3) cold-eyes critic/blind test, or (4) async long wait. Skip <=3-step <15K tasks (~33K cold-start floor) or tight main-context micro-edits.",
            f"- Parallelism: N=1..4 heterogeneous -> `invoke_subagent` (disjoint file ownership or `Workspace=\"share\"`; single-GPU strictly N=1). N>=4 homogeneous fan-out or T1->T2/T3 funnels -> `run_workflow` (batch 4-6, `with_budget`, JSON `schema`). >={ask_thresh} concurrent T2/T3 flagships ask user.",
            "- Failure-mode tiering: objective exit-code/schema or Map triage -> T0/T1; open aesthetics, dense forensics, ambiguous architecture, or tail-recovery -> T2/T3.",
            "- Evidence & spot-check: research/forensics write citations to `scratch/subagents/<slug>.md` (keep `send_message` <=15 lines). Treat replies as drafts; O(1) spot-check via `<subagent_blackbox_index>` only on flagged errors/thin coverage or 1-2 load-bearing premises before irreversible decisions.",
            "</subagent_model_routing>",
        ]
    )
    return "\n".join(lines)


def _detect_model_drift(
    policy: Dict[str, Any],
    harness: str,
    observed_candidates: List[str],
    policy_path: Optional[Path],
) -> Optional[str]:
    """Return a 1-line user_markdown note if an unknown concrete model is observed."""
    harnesses = policy.get("harnesses") if isinstance(policy.get("harnesses"), dict) else {}
    hcfg = harnesses.get(harness) if isinstance(harnesses.get(harness), dict) else {}
    known = {str(m).strip().lower() for m in (hcfg.get("known_observed_models") or []) if str(m).strip()}
    if not known:
        return None

    ignored = {"", "auto", "default", "inherit", "flash", "flash_lite", "pro"}
    unknown: List[str] = []
    for cand in observed_candidates:
        c = str(cand or "").strip()
        cl = c.lower()
        if cl in ignored or cl in known:
            continue
        if c not in unknown:
            unknown.append(c)

    if not unknown:
        return None
    p_hint = str(policy_path) if policy_path else "model_policy.json"
    return (
        f"> **Model Policy Drift Notice**: Observed new model `{', '.join(unknown)}` not yet in "
        f"`{p_hint}` (`known_observed_models`). Current T0-T3 tiers remain pinned until you promote or ban it."
    )


def run_hook(
    harness: str,
    event: str,
    data: Dict[str, Any],
    policy_path: str = "",
) -> Dict[str, Any]:
    policy, resolved_path = load_policy(policy_path)
    if not policy:
        return {}

    if harness != "agy":
        if event != "SessionStart":
            return {}
        text = build_routing_text(policy, harness)
        return {
            "hookSpecificOutput": {
                "hookEventName": event,
                "additionalContext": text,
            }
        }

    # AGY: SessionStart returns {} to guarantee 0% subagent/Swarm leakage.
    if event != "PreInvocation":
        return {}

    # AGY PreInvocation populates `lastUserInput` strictly for human turns (empty for subagents).
    last_user = str(data.get("lastUserInput") or "").strip()
    transcript_raw_path = str(data.get("transcriptPath") or data.get("transcript_path") or "")
    tp = _resolve_compact_transcript(transcript_raw_path)

    epoch_id = -1
    already_in_log = False
    has_user_in_log = False
    latest_model = ""

    if tp is not None:
        try:
            raw = tp.read_bytes()
            epoch_id, already_in_log, has_user_in_log, latest_model = _inspect_epoch_and_presence(raw)
        except OSError:
            pass

    # Strictly require a real human session (zero leakage into subagents)
    if epoch_id == -2 or (not last_user and not has_user_in_log):
        return {}
    if already_in_log:
        return {}

    conv_id = str(data.get("conversationId") or data.get("sessionId") or "default")
    st_path = _state_file_path(data)
    state = _load_state(st_path)
    rec = state.get(conv_id)
    if not isinstance(rec, dict):
        rec = {}

    injected_epochs = rec.get("epochs") if isinstance(rec.get("epochs"), list) else []
    if epoch_id in injected_epochs:
        return {}

    text = build_routing_text(policy, "agy")
    inject_steps: List[Dict[str, Any]] = [{"systemMessage": {"systemMessage": text}}]

    # Passive 0-model-token drift notice (at most once per conversation)
    if not rec.get("drift_checked"):
        drift_md = _detect_model_drift(
            policy,
            "agy",
            [str(data.get("modelName") or ""), latest_model],
            resolved_path,
        )
        rec["drift_checked"] = True
        if drift_md:
            inject_steps.append(
                {
                    "systemMessage": {
                        "systemMessage": "",
                        "metadata": {"user_markdown": drift_md},
                    }
                }
            )

    injected_epochs.append(epoch_id)
    rec["epochs"] = injected_epochs[-12:]
    state[conv_id] = rec
    _save_state(st_path, state)
    return {"injectSteps": inject_steps}


def main() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--harness", default="agy", choices=["agy", "codex", "claude-code", "pi"])
    parser.add_argument("--event", default="", help="Lifecycle event: SessionStart or PreInvocation")
    parser.add_argument("--policy", default="", help="Optional path to model_policy.json")
    parser.add_argument("--inspect", action="store_true", help="Print rendered routing block and exit")
    args, _ = parser.parse_known_args()

    if args.inspect:
        policy, p = load_policy(args.policy)
        text = build_routing_text(policy, args.harness)
        est_tokens = max(1, len(text) // 4)
        print(f"# Policy: {p}")
        print(f"# Harness: {args.harness} | chars={len(text)} | ~{est_tokens} tokens")
        print(text)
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
