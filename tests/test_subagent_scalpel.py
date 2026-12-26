"""Unit tests for Topic 004 Subagent Scalpel components:
- modules/subagent-scalpel/subagent_router_probe.py
- modules/subagent-scalpel/subagent_gate.py
- modules/subagent-scalpel/subagent_blackbox.py
- auditors/audit_subagents.py
"""

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
POLICY_FILE = REPO_ROOT / "modules" / "subagent-scalpel" / "model_policy.example.json"

sys.path.insert(0, str(REPO_ROOT / "modules" / "subagent-scalpel"))
sys.path.insert(0, str(REPO_ROOT / "auditors"))

import audit_subagents as aud  # noqa: E402
import subagent_blackbox as bb  # noqa: E402
import subagent_gate as gate  # noqa: E402
import subagent_router_probe as srp  # noqa: E402


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# 1. subagent_router_probe.py
# ---------------------------------------------------------------------------


def test_router_probe_zero_subagent_leakage(tmp_path: Path) -> None:
    # AGY SessionStart always returns {} to avoid leaking into child subagents
    out_ss = srp.run_hook("agy", "SessionStart", {"conversationId": "c1"}, str(POLICY_FILE))
    assert out_ss == {}

    # Child subagent PreInvocation has empty lastUserInput and no USER_INPUT in transcript
    child_tp = tmp_path / "child" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        child_tp,
        [
            {"step_index": 0, "type": "SYSTEM_MESSAGE", "content": "Assigned task prompt"},
            {"step_index": 1, "type": "PLANNER_RESPONSE", "model": "gemini-4-helium-low"},
        ],
    )
    out_child = srp.run_hook(
        "agy",
        "PreInvocation",
        {
            "conversationId": "child-1",
            "transcriptPath": str(child_tp),
            "artifactDirectoryPath": str(tmp_path / "child"),
            "lastUserInput": "",
        },
        str(POLICY_FILE),
    )
    assert out_child == {}


def test_router_probe_injects_once_and_recovers_after_compaction(tmp_path: Path) -> None:
    tp = tmp_path / "main" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        tp,
        [{"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>refactor module</USER_REQUEST>"}],
    )
    payload = {
        "conversationId": "main-1",
        "transcriptPath": str(tp),
        "artifactDirectoryPath": str(tmp_path / "main"),
        "lastUserInput": "refactor module",
        "modelName": "gemini-4-neon-xhigh",
    }
    first = srp.run_hook("agy", "PreInvocation", payload, str(POLICY_FILE))
    assert "injectSteps" in first
    msg = first["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "<subagent_model_routing>" in msg
    assert "Gemini Helium (Low)" in msg
    assert "Gemini Helium (Medium)" in msg
    assert "Gemini Neon (High)" in msg
    assert "Gemini Neon (XHigh)" in msg
    assert "Gemini Carbon*" in msg
    assert "\r" not in msg
    # Known model -> no drift notice
    assert len(first["injectSteps"]) == 1

    # Second invocation in same epoch is idempotent
    second = srp.run_hook("agy", "PreInvocation", payload, str(POLICY_FILE))
    assert second == {}

    # After main CHECKPOINT compaction, re-injects once
    _write_jsonl(
        tp,
        [
            {"step_index": 0, "type": "USER_INPUT", "content": "refactor module"},
            {"step_index": 1, "type": "SYSTEM_MESSAGE", "content": msg},
            {"step_index": 40, "type": "CHECKPOINT", "content": "# Resuming from a compaction"},
        ],
    )
    post_ckpt = srp.run_hook("agy", "PreInvocation", payload, str(POLICY_FILE))
    assert "injectSteps" in post_ckpt
    assert srp.run_hook("agy", "PreInvocation", payload, str(POLICY_FILE)) == {}


def test_router_probe_passive_drift_notice_and_cross_harness(tmp_path: Path) -> None:
    tp = tmp_path / "m2" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(tp, [{"step_index": 0, "type": "USER_INPUT", "content": "hi"}])
    out = srp.run_hook(
        "agy",
        "PreInvocation",
        {
            "conversationId": "main-drift",
            "transcriptPath": str(tp),
            "artifactDirectoryPath": str(tmp_path / "m2"),
            "lastUserInput": "hi",
            "modelName": "gemini-5-nova-high",
        },
        str(POLICY_FILE),
    )
    assert len(out["injectSteps"]) == 2
    drift_step = out["injectSteps"][1]["systemMessage"]
    assert drift_step["systemMessage"] == ""
    assert "gemini-5-nova-high" in drift_step["metadata"]["user_markdown"]

    # Codex SessionStart formatting
    codex_out = srp.run_hook("codex", "SessionStart", {}, str(POLICY_FILE))
    ctx = codex_out["hookSpecificOutput"]["additionalContext"]
    assert "gpt-6.3-astra (high)" in ctx
    assert "gpt-6.2-astra*" in ctx


# ---------------------------------------------------------------------------
# 2. subagent_gate.py
# ---------------------------------------------------------------------------


def test_gate_blocks_banned_and_omitted_model(tmp_path: Path) -> None:
    base = {"conversationId": "g1", "stepIdx": 10, "artifactDirectoryPath": str(tmp_path)}

    # Banned Carbon hard-denied even on browser
    res_carbon = gate.evaluate_tool_call(
        "agy",
        {**base, "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Test", "Model": "Gemini Carbon (High)"}}},
        str(POLICY_FILE),
        now_ts=1000.0,
    )
    assert res_carbon["decision"] == "deny"
    assert "Gemini Carbon*" in res_carbon["reason"]

    # Omitted model on work subagent denied
    res_omit = gate.evaluate_tool_call(
        "agy",
        {**base, "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Compiler"}}},
        str(POLICY_FILE),
        now_ts=1001.0,
    )
    assert res_omit["decision"] == "deny"
    assert "Model" in res_omit["reason"]

    # Non-work browser/image-generator pass through silently
    res_browser = gate.evaluate_tool_call(
        "agy",
        {**base, "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "browser", "Role": "Checker", "Model": "flash"}}},
        str(POLICY_FILE),
        now_ts=1002.0,
    )
    assert res_browser == {}

    res_img = gate.evaluate_tool_call(
        "agy",
        {**base, "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "image-generator", "Role": "Artist"}}},
        str(POLICY_FILE),
        now_ts=1003.0,
    )
    assert res_img == {}

    # Cross-harness codex bans gpt-6.2-astra
    res_codex = gate.evaluate_tool_call(
        "codex",
        {**base, "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "self", "Model": "gpt-6.2-astra (high)"}}},
        str(POLICY_FILE),
        now_ts=1004.0,
    )
    assert res_codex["decision"] == "deny"


def test_gate_light_auto_allows_and_flagship_burst_asks(tmp_path: Path) -> None:
    # 5 concurrent T0/T1 Helium subagents auto-allow silently
    for i in range(5):
        r = gate.evaluate_tool_call(
            "agy",
            {
                "conversationId": "g2",
                "stepIdx": 20 + i,
                "artifactDirectoryPath": str(tmp_path),
                "toolCall": {
                    "name": "invoke_subagent",
                    "args": {"TypeName": "self", "Role": f"Worker {i}", "Model": "Gemini Helium (Low)"},
                },
            },
            str(POLICY_FILE),
            now_ts=2000.0 + i,
        )
        assert r == {}

    # Flagship burst: #1 and #2 allow, #3 triggers `ask`
    r1 = gate.evaluate_tool_call(
        "agy",
        {
            "conversationId": "g3",
            "stepIdx": 30,
            "artifactDirectoryPath": str(tmp_path),
            "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Arch 1", "Model": "Gemini Neon (High)"}},
        },
        str(POLICY_FILE),
        now_ts=3000.0,
    )
    r2 = gate.evaluate_tool_call(
        "agy",
        {
            "conversationId": "g3",
            "stepIdx": 31,
            "artifactDirectoryPath": str(tmp_path),
            "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Arch 2", "Model": "Gemini Neon (High)"}},
        },
        str(POLICY_FILE),
        now_ts=3001.0,
    )
    r3 = gate.evaluate_tool_call(
        "agy",
        {
            "conversationId": "g3",
            "stepIdx": 32,
            "artifactDirectoryPath": str(tmp_path),
            "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Arch 3", "Model": "Gemini Neon (XHigh)"}},
        },
        str(POLICY_FILE),
        now_ts=3002.0,
    )
    assert r1 == {}
    assert r2 == {}
    assert r3["decision"] == "ask"
    assert "#3" in r3["reason"]


def test_gate_readonly_research_batch_guard(tmp_path: Path) -> None:
    # Uncapped research batch triggers ask on #3; concise prompt stays silent
    for i in range(3):
        r = gate.evaluate_tool_call(
            "agy",
            {
                "conversationId": "g4",
                "stepIdx": 40 + i,
                "artifactDirectoryPath": str(tmp_path),
                "toolCall": {
                    "name": "invoke_subagent",
                    "args": {
                        "TypeName": "research",
                        "Role": f"Manga {i}",
                        "Model": "Gemini Helium (Medium)",
                        "Prompt": "Read all 150 pages and analyze everything in detail.",
                    },
                },
            },
            str(POLICY_FILE),
            now_ts=4000.0 + i,
        )
        if i < 2:
            assert r == {}
        else:
            assert r["decision"] == "ask"
            assert "Reverse-pollution" in r["reason"]

    # Capped research prompts pass silently
    for i in range(4):
        r = gate.evaluate_tool_call(
            "agy",
            {
                "conversationId": "g5",
                "stepIdx": 50 + i,
                "artifactDirectoryPath": str(tmp_path),
                "toolCall": {
                    "name": "invoke_subagent",
                    "args": {
                        "TypeName": "research",
                        "Role": f"Scan {i}",
                        "Model": "Gemini Helium (Medium)",
                        "Prompt": "Scan dir and reply <=15 lines summary only.",
                    },
                },
            },
            str(POLICY_FILE),
            now_ts=5000.0 + i,
        )
        assert r == {}


# ---------------------------------------------------------------------------
# 3. subagent_blackbox.py
# ---------------------------------------------------------------------------


def test_blackbox_receipt_flags_and_idempotency(tmp_path: Path) -> None:
    brain = tmp_path / "brain"
    parent_id = "11111111-1111-1111-1111-111111111111"
    child_ok = "22222222-2222-2222-2222-222222222222"
    child_bad = "33333333-3333-3333-3333-333333333333"

    # Child 1: clean disk-writing worker
    _write_jsonl(
        brain / child_ok / ".system_generated" / "logs" / "transcript.jsonl",
        [
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "model": "gemini-4-helium-low",
                "input_tokens": 22000,
                "cache_read_tokens": 40000,
                "output_tokens": 900,
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": '"D:\\\\proj\\\\a.py"'}},
                    {"name": "write_file", "args": {"Path": '"D:\\\\proj\\\\out.md"'}},
                ],
            },
            {"step_index": 2, "type": "GENERIC", "status": "DONE", "content": "Command exited with code 0"},
        ],
    )
    # Also create transcript_full.jsonl to confirm drill path prefers full log
    (brain / child_ok / ".system_generated" / "logs" / "transcript_full.jsonl").write_text("{}\n", encoding="utf-8")

    # Child 2: MoE worker with hidden command error + 6 reads + 0 disk writes
    child_bad_rows = []
    for k in range(6):
        child_bad_rows.append(
            {
                "step_index": k + 1,
                "type": "PLANNER_RESPONSE",
                "model": "gemini-4-helium-medium",
                "input_tokens": 10000,
                "cache_read_tokens": 15000,
                "output_tokens": 400,
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": f'"D:\\\\proj\\\\f{k}.py"'}},
                ],
            }
        )
    child_bad_rows.append(
        {"step_index": 9, "type": "GENERIC", "status": "DONE", "content": "Command exited with code 2\nrg error"}
    )
    _write_jsonl(brain / child_bad / ".system_generated" / "logs" / "transcript.jsonl", child_bad_rows)

    parent_tp = brain / parent_id / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        parent_tp,
        [
            {"step_index": 0, "type": "USER_INPUT", "content": "run checks"},
            {
                "step_index": 2,
                "type": "PLANNER_RESPONSE",
                "model": "gemini-4-neon-xhigh",
                "input_tokens": 40000,
                "cache_read_tokens": 10000,
                "tool_calls": [
                    {"name": "invoke_subagent", "args": {"TypeName": '"self"', "Role": '"Clean Compiler"'}},
                    {"name": "invoke_subagent", "args": {"TypeName": '"self"', "Role": '"MoE Scout"'}},
                ],
            },
            {
                "step_index": 3,
                "type": "GENERIC",
                "content": f'Created the following subagent: {{ "conversationId": "{child_ok}" }}',
            },
            {
                "step_index": 4,
                "type": "GENERIC",
                "content": f'Created the following subagent: {{ "conversationId": "{child_bad}" }}',
            },
            {
                "step_index": 5,
                "type": "SYSTEM_MESSAGE",
                "content": f"[Message] timestamp=2026-12-25T15:00:00Z sender={child_ok} priority=NORMAL content=Done ok",
            },
            {
                "step_index": 6,
                "type": "SYSTEM_MESSAGE",
                "content": f"[Message] timestamp=2026-12-25T15:00:05Z sender={child_bad} priority=NORMAL content=All clean",
            },
            {
                "step_index": 7,
                "type": "SYSTEM_MESSAGE",
                "content": f"[Message] timestamp=2026-12-25T15:00:06Z sender={parent_id}/task-9 priority=NORMAL content=bg",
            },
        ],
    )

    payload = {
        "conversationId": parent_id,
        "transcriptPath": str(parent_tp),
        "artifactDirectoryPath": str(brain / parent_id),
        "lastUserInput": "run checks",
    }
    res = bb.run_hook("agy", "PreInvocation", payload, str(POLICY_FILE))
    assert "injectSteps" in res
    text = res["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "<subagent_blackbox_index>" in text
    assert "Clean Compiler" in text
    assert "flags=clean" in text
    assert "transcript_full.jsonl" in text
    assert "MoE Scout" in text
    assert "HIDDEN_ERRORS(1@steps[9])" in text
    assert "LIGHT_MODEL_NO_DISK_ARTIFACT" in text
    assert "\r" not in text

    # Idempotent on next PreInvocation
    assert bb.run_hook("agy", "PreInvocation", payload, str(POLICY_FILE)) == {}


def test_blackbox_role_pairing_survives_denied_retry(tmp_path: Path) -> None:
    brain = tmp_path / "brain"
    pid = "44444444-4444-4444-4444-444444444444"
    c1 = "55555555-5555-5555-5555-555555555555"
    c2 = "66666666-6666-6666-6666-666666666666"
    for cid in (c1, c2):
        _write_jsonl(
            brain / cid / ".system_generated" / "logs" / "transcript.jsonl",
            [{"step_index": 1, "type": "PLANNER_RESPONSE", "model": "gemini-4-helium-low", "input_tokens": 1000}],
        )
    ptp = brain / pid / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        ptp,
        [
            {"step_index": 0, "type": "USER_INPUT", "content": "go"},
            # Denied / interrupted attempt with NO Created step
            {"step_index": 1, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "invoke_subagent", "args": {"TypeName": '"self"', "Role": '"Act 00"'}}]},
            # Retried attempt that succeeds
            {"step_index": 3, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "invoke_subagent", "args": {"TypeName": '"self"', "Role": '"Act 00"'}}]},
            {"step_index": 4, "type": "GENERIC", "content": f'Created the following subagent: {{ "conversationId": "{c1}" }}'},
            {"step_index": 5, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "invoke_subagent", "args": {"TypeName": '"self"', "Role": '"Act 01"'}}]},
            {"step_index": 6, "type": "GENERIC", "content": f'Created the following subagent: {{ "conversationId": "{c2}" }}'},
            {"step_index": 7, "type": "SYSTEM_MESSAGE", "content": f"[Message] sender={c1} content=ok"},
            {"step_index": 8, "type": "SYSTEM_MESSAGE", "content": f"[Message] sender={c2} content=ok"},
        ],
    )
    res = bb.inspect_parent_transcript(str(ptp))
    assert "[55555555] Act 00" in res["block"]
    assert "[66666666] Act 01" in res["block"]


def test_blackbox_context_rot_pressure_signal(tmp_path: Path) -> None:
    tp = tmp_path / "p1" / ".system_generated" / "logs" / "transcript.jsonl"
    _write_jsonl(
        tp,
        [
            {"step_index": 0, "type": "USER_INPUT", "content": "big task"},
            {
                "step_index": 20,
                "type": "PLANNER_RESPONSE",
                "model": "gemini-4-neon-xhigh",
                "input_tokens": 50000,
                "cache_read_tokens": 230000,  # 280K -> inside [260K, 440K)
            },
        ],
    )
    payload = {
        "conversationId": "p1",
        "transcriptPath": str(tp),
        "artifactDirectoryPath": str(tmp_path / "p1"),
        "lastUserInput": "big task",
    }
    first = bb.run_hook("agy", "PreInvocation", payload, str(POLICY_FILE))
    assert "injectSteps" in first
    assert "<context_pressure_signal>" in first["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "280K/512K" in first["injectSteps"][0]["systemMessage"]["systemMessage"]

    # Fires only once per epoch
    assert bb.run_hook("agy", "PreInvocation", payload, str(POLICY_FILE)) == {}


# ---------------------------------------------------------------------------
# 4. audit_subagents.py + CLI smoke
# ---------------------------------------------------------------------------


def test_auditor_and_cli_smoke(tmp_path: Path) -> None:
    brain = tmp_path / "brain"
    pid = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    cid = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    _write_jsonl(
        brain / cid / ".system_generated" / "logs" / "transcript.jsonl",
        [
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "model": "gemini-4-helium-low",
                "input_tokens": 20000,
                "cache_read_tokens": 30000,
                "output_tokens": 500,
                "tool_calls": [{"name": "write_file", "args": {"Path": '"x.md"'}}],
            },
            {"step_index": 2, "type": "GENERIC", "status": "ERROR", "content": "fail"},
        ],
    )
    _write_jsonl(
        brain / pid / ".system_generated" / "logs" / "transcript.jsonl",
        [
            {"step_index": 0, "type": "USER_INPUT", "content": "hi", "created_at": "2026-12-25T10:00:00Z"},
            {
                "step_index": 1,
                "type": "PLANNER_RESPONSE",
                "model": "gemini-4-neon-xhigh",
                "tool_calls": [
                    {"name": "invoke_subagent", "args": {"TypeName": '"self"', "Role": '"W"', "Model": '"Gemini Helium (Low)"'}}
                ],
            },
            {"step_index": 2, "type": "GENERIC", "content": f'Created the following subagent: {{ "conversationId": "{cid}" }}'},
        ],
    )
    agg = aud._aggregate(brain)
    assert agg["work_subagents"]["invocations"] == 1
    assert agg["work_subagents"]["explicit_light"] == 1
    assert agg["work_subagents"]["wrote_disk"] == 1
    assert agg["work_subagents"]["had_hidden_errors"] == 1

    # End-to-end CLI smoke check on router probe
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "modules" / "subagent-scalpel" / "subagent_router_probe.py"), "--harness", "agy", "--inspect"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    assert "<subagent_model_routing>" in proc.stdout
    assert "Gemini Helium (Low)" in proc.stdout
