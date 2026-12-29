"""Unit tests for modules/compaction-unblind/compaction_unblind.py and browser-checkpoint guard."""

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "modules" / "compaction-unblind"))
sys.path.insert(0, str(REPO_ROOT / "modules" / "env-probe"))

import compaction_unblind as cu  # noqa: E402
import session_env_probe as sep  # noqa: E402


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )


def _run_cli(script: Path, payload: dict, extra_args: list[str] | None = None) -> dict:
    cmd = [sys.executable, str(script), "--harness", "agy", "--event", "PreInvocation"]
    if extra_args:
        cmd.extend(extra_args)
    proc = subprocess.run(
        cmd,
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(proc.stdout.strip())


def test_fast_path_no_checkpoint(tmp_path: Path) -> None:
    tp = tmp_path / "transcript.jsonl"
    _write_jsonl(
        tp,
        [
            {"step_index": 0, "type": "USER_INPUT", "content": "hello"},
            {"step_index": 1, "type": "PLANNER_RESPONSE", "content": "hi"},
        ],
    )
    out = cu._run_hook(
        "agy",
        "PreInvocation",
        {"conversationId": "c1", "transcriptPath": str(tp), "artifactDirectoryPath": str(tmp_path)},
    )
    assert out == {}


def test_browser_checkpoint_ignored_by_both_probes(tmp_path: Path) -> None:
    tp = tmp_path / "transcript.jsonl"
    _write_jsonl(
        tp,
        [
            {"step_index": 0, "type": "GENERIC", "content": "[Browser Step 1]"},
            {
                "step_index": 39,
                "type": "CHECKPOINT",
                "content": "# Browser Session Checkpoint\n\n# Parent Agent Messages\n...",
            },
        ],
    )
    payload = {
        "conversationId": "browser-sub-1",
        "transcriptPath": str(tp),
        "artifactDirectoryPath": str(tmp_path),
    }
    assert cu._run_hook("agy", "PreInvocation", payload) == {}
    assert sep._find_unrecovered_checkpoint(str(tp)) is None


def test_track_a_text_only_compaction(tmp_path: Path) -> None:
    tp = tmp_path / "transcript.jsonl"
    _write_jsonl(
        tp,
        [
            {"step_index": 0, "type": "USER_INPUT", "content": "fix tests"},
            {
                "step_index": 5,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "edit_file", "args": {"Path": '"D:\\\\proj\\\\app.py"'}},
                    {"name": "read_file", "args": {"Path": '"D:\\\\proj\\\\README.md"'}},
                ],
            },
            {
                "step_index": 12,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "edit_file", "args": {"Path": '"d:\\\\proj\\\\app.py"'}},
                    {"name": "write_file", "args": {"Path": '"D:\\\\proj\\\\tests\\\\test_app.py"'}},
                ],
            },
            {
                "step_index": 50,
                "type": "CHECKPOINT",
                "content": "# Resuming from a compaction\nSummary...",
            },
        ],
    )
    res = cu.inspect_transcript(str(tp))
    assert res["triggered"] is True
    assert res["track"] == "TEXT_ONLY"
    notice = res["notice"]
    assert "<compaction_unblind_notice>" in notice
    assert "visual" not in notice.lower()
    assert "audio" not in notice.lower()
    assert "app.py (2x, step 12)" in notice
    assert "test_app.py (step 12)" in notice
    assert str(tp) in notice


def test_track_b_multimodal_topology_cap_and_dedup(tmp_path: Path) -> None:
    tp = tmp_path / "transcript.jsonl"
    rows: list[dict] = [
        {
            "step_index": 1,
            "type": "USER_INPUT",
            "content": "check this",
            "media": [
                {
                    "mime_type": "image/png",
                    "uri": "file:///C:/brain/sess/.user_uploaded/ref_01.png",
                }
            ],
        },
        # Re-reading the same uploaded image should not double-count into read_files
        {
            "step_index": 2,
            "type": "PLANNER_RESPONSE",
            "tool_calls": [
                {"name": "read_file", "args": {"Path": '"C:\\\\brain\\\\sess\\\\.user_uploaded\\\\ref_01.png"'}},
            ],
        },
    ]
    # 8 distinct directories + 1 draft directory with 10 images + video & audio
    for i in range(8):
        rows.append(
            {
                "step_index": 10 + i,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": f'"D:\\\\proj\\\\dir_{i}\\\\shot_{i}.png"'}},
                ],
            }
        )
    for j in range(10):
        rows.append(
            {
                "step_index": 30 + j,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": f'"C:\\\\brain\\\\sess\\\\draft_{j}.jpg"'}},
                ],
            }
        )
    rows.append(
        {
            "step_index": 45,
            "type": "PLANNER_RESPONSE",
            "tool_calls": [
                {"name": "read_file", "args": {"Path": '"D:\\\\proj\\\\previs\\\\cam.mp4"'}},
                {"name": "read_file", "args": {"Path": '"D:\\\\proj\\\\audio\\\\voice.wav"'}},
                {"name": "write_file", "args": {"Path": '"D:\\\\proj\\\\launch_pack.md"'}},
            ],
        }
    )
    rows.append(
        {
            "step_index": 60,
            "type": "CHECKPOINT",
            "content": "# Resuming from a compaction\nSummary...",
        }
    )
    _write_jsonl(tp, rows)

    res = cu.inspect_transcript(str(tp))
    assert res["triggered"] is True
    assert res["track"] == "MULTIMODAL"
    assert res["upload_count"] == 1
    assert res["read_media_count"] == 20  # 8 + 10 + 1 mp4 + 1 wav (upload deduped)
    notice = res["notice"]
    assert "18 images, 1 video, 1 audio file, 1 user upload" in notice
    assert "User uploads (1 total):" in notice
    assert f"latest {cu.MAX_MEDIA_DIRS} of 11 dirs" in notice
    assert "10 files, step 39, latest: draft_9.jpg" in notice
    assert "launch_pack.md (step 45)" in notice
    assert "\r" not in notice


def test_idempotency_and_second_compaction_epoch(tmp_path: Path) -> None:
    tp = tmp_path / "transcript.jsonl"
    rows = [
        {
            "step_index": 1,
            "type": "USER_INPUT",
            "media": [{"mime_type": "image/jpeg", "uri": "C:/brain/s/.user_uploaded/hero.jpg"}],
        },
        {"step_index": 50, "type": "CHECKPOINT", "content": "# Resuming from a compaction\n1"},
    ]
    _write_jsonl(tp, rows)
    payload = {
        "conversationId": "conv-epoch",
        "transcriptPath": str(tp),
        "artifactDirectoryPath": str(tmp_path),
    }

    first = _run_cli(REPO_ROOT / "modules" / "compaction-unblind" / "compaction_unblind.py", payload)
    assert "injectSteps" in first
    text1 = first["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "<compaction_unblind_notice>" in text1
    assert "step 50" in text1

    # Second call in same compaction epoch -> suppressed via state file
    second = _run_cli(REPO_ROOT / "modules" / "compaction-unblind" / "compaction_unblind.py", payload)
    assert second == {}

    # Second compaction epoch at step 120 -> triggers again AND preserves Epoch 0 upload
    rows.append({"step_index": 51, "type": "SYSTEM_MESSAGE", "content": text1})
    rows.append({"step_index": 120, "type": "CHECKPOINT", "content": "# Resuming from a compaction\n2"})
    _write_jsonl(tp, rows)

    third = _run_cli(REPO_ROOT / "modules" / "compaction-unblind" / "compaction_unblind.py", payload)
    assert "injectSteps" in third
    text3 = third["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "step 120" in text3
    assert "hero.jpg" in text3


def test_transcript_marker_dedup_without_state_file(tmp_path: Path) -> None:
    tp = tmp_path / "transcript.jsonl"
    _write_jsonl(
        tp,
        [
            {"step_index": 50, "type": "CHECKPOINT", "content": "# Resuming from a compaction"},
            {
                "step_index": 52,
                "type": "SYSTEM_MESSAGE",
                "content": "injected: <compaction_unblind_notice>\n...\n</compaction_unblind_notice>",
            },
        ],
    )
    out = cu._run_hook(
        "agy",
        "PreInvocation",
        {"conversationId": "fresh-state", "transcriptPath": str(tp), "artifactDirectoryPath": str(tmp_path)},
    )
    assert out == {}


def test_browser_evidence_filtered_and_read_only_anchors_captured(tmp_path: Path) -> None:
    tp = tmp_path / "transcript.jsonl"
    _write_jsonl(
        tp,
        [
            {"step_index": 0, "type": "USER_INPUT", "content": "continue"},
            {
                "step_index": 5,
                "type": "PLANNER_RESPONSE",
                "tool_calls": [
                    {"name": "read_file", "args": {"Path": '"C:\\\\brain\\\\s1\\\\browser_evidence\\\\sub1\\\\final_step_76.png"'}},
                    {"name": "read_file", "args": {"Path": '"D:\\\\proj\\\\renders\\\\poster_v5.png"'}},
                    {"name": "read_file", "args": {"Path": '"D:\\\\proj\\\\.agents\\\\skills\\\\media-inspection\\\\SKILL.md"'}},
                    {"name": "read_file", "args": {"Path": '"D:\\\\proj\\\\projects\\\\004\\\\PROJECT.md"'}},
                    {"name": "read_file", "args": {"Path": '"D:\\\\proj\\\\AGENTS.md"'}},
                    {"name": "edit_file", "args": {"Path": '"D:\\\\proj\\\\projects\\\\004\\\\PROJECT.md"'}},
                ],
            },
            {"step_index": 40, "type": "CHECKPOINT", "content": "# Resuming from a compaction"},
        ],
    )
    res = cu.inspect_transcript(str(tp))
    assert res["triggered"] is True
    assert res["read_media_count"] == 1  # browser_evidence excluded
    assert res["anchor_count"] == 3
    notice = res["notice"]
    assert "final_step_76.png" not in notice
    assert "poster_v5.png" in notice
    assert "Active read-only skills/anchors (latest 2):" in notice
    assert "media-inspection\\SKILL.md" in notice or "media-inspection/SKILL.md" in notice
    assert "AGENTS.md" in notice
    # PROJECT.md is already in Recently edited, so it must not be duplicated in read-only anchors
    anchor_part = notice.split("Active read-only skills/anchors")[1]
    assert "PROJECT.md" not in anchor_part


def test_epoch_scoped_media_and_compact_transcript_resolution(tmp_path: Path) -> None:
    compact = tmp_path / "transcript.jsonl"
    full = tmp_path / "transcript_full.jsonl"
    rows = [
        {"step_index": 0, "type": "USER_INPUT", "content": "epoch 0"},
        {
            "step_index": 10,
            "type": "PLANNER_RESPONSE",
            "tool_calls": [
                {"name": "read_file", "args": {"Path": '"D:\\\\proj\\\\old_proj\\\\ep0_img.png"'}},
                {"name": "read_file", "args": {"Path": '"D:\\\\proj\\\\.agents\\\\skills\\\\old-skill\\\\SKILL.md"'}},
            ],
        },
        {"step_index": 50, "type": "CHECKPOINT", "content": "# Resuming from a compaction\n1"},
        {
            "step_index": 51,
            "type": "SYSTEM_MESSAGE",
            "content": "<compaction_unblind_notice>old</compaction_unblind_notice>",
        },
        {
            "step_index": 60,
            "type": "PLANNER_RESPONSE",
            "tool_calls": [
                {"name": "read_file", "args": {"Path": '"D:\\\\proj\\\\new_proj\\\\ep1_img.png"'}},
            ],
        },
        {"step_index": 100, "type": "CHECKPOINT", "content": "# Resuming from a compaction\n2"},
    ]
    _write_jsonl(compact, rows)
    _write_jsonl(full, rows)

    out = cu._run_hook(
        "agy",
        "PreInvocation",
        {
            "conversationId": "conv-ep-scope",
            "transcriptPath": str(full),
            "artifactDirectoryPath": str(tmp_path),
        },
    )
    text = out["injectSteps"][0]["systemMessage"]["systemMessage"]
    # Current epoch media only -> old_proj excluded, new_proj included
    assert "ep1_img.png" in text
    assert "ep0_img.png" not in text
    assert "in this epoch (1 image)" in text
    # Skills/anchors still preserved across epochs
    assert "old-skill" in text
    # Resolved sibling compact transcript.jsonl instead of transcript_full.jsonl
    assert str(compact) in text
    assert "transcript_full.jsonl" not in text


def test_pre_compact_runway_nudge_once_per_epoch_and_subagent_safe(tmp_path: Path) -> None:
    tp = tmp_path / "transcript.jsonl"
    rows = [
        {"step_index": 0, "type": "USER_INPUT", "content": "big task"},
        {
            "step_index": 10,
            "type": "PLANNER_RESPONSE",
            "input_tokens": 12000,
            "cache_read_tokens": 450000,
        },
    ]
    _write_jsonl(tp, rows)

    # Subagent (empty lastUserInput) must never receive UI nudge
    sub_out = cu._run_hook(
        "agy",
        "PreInvocation",
        {
            "conversationId": "c-nudge",
            "transcriptPath": str(tp),
            "artifactDirectoryPath": str(tmp_path),
            "lastUserInput": "",
        },
    )
    assert sub_out == {}

    # Main human session at 462K -> fires once with systemMessage == "" and user_markdown
    payload = {
        "conversationId": "c-nudge",
        "transcriptPath": str(tp),
        "artifactDirectoryPath": str(tmp_path),
        "lastUserInput": "continue",
    }
    first = cu._run_hook("agy", "PreInvocation", payload)
    assert "injectSteps" in first
    sm = first["injectSteps"][0]["systemMessage"]
    assert sm["systemMessage"] == ""
    assert "462K / 512K" in sm["metadata"]["user_markdown"]
    assert "/compact" in sm["metadata"]["user_markdown"]

    # Second PreInvocation in same epoch -> suppressed (no spam)
    assert cu._run_hook("agy", "PreInvocation", payload) == {}

    # After a new CHECKPOINT + climbing back above 440K in Epoch 1 -> fires again once
    rows.append({"step_index": 50, "type": "CHECKPOINT", "content": "# Resuming from a compaction"})
    rows.append(
        {
            "step_index": 52,
            "type": "SYSTEM_MESSAGE",
            "content": "<compaction_unblind_notice>recovered</compaction_unblind_notice>",
        }
    )
    rows.append(
        {
            "step_index": 80,
            "type": "PLANNER_RESPONSE",
            "input_tokens": 5000,
            "cache_read_tokens": 445000,
        }
    )
    _write_jsonl(tp, rows)
    third = cu._run_hook("agy", "PreInvocation", payload)
    assert "450K / 512K" in third["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"]
    assert cu._run_hook("agy", "PreInvocation", payload) == {}


def test_pre_compact_nudge_ignores_literal_user_input_marker_in_generic_output(tmp_path: Path) -> None:
    """Structured USER_INPUT check must reject transcripts that only mention "USER_INPUT" in tool output."""
    tp = tmp_path / "child_nudge.jsonl"
    _write_jsonl(
        tp,
        [
            {"step_index": 0, "type": "SYSTEM_MESSAGE", "content": "Assigned task"},
            {"step_index": 1, "type": "GENERIC", "content": 'if b\'"USER_INPUT"\' not in raw:\n{"type": "USER_INPUT"}'},
            {
                "step_index": 2,
                "type": "PLANNER_RESPONSE",
                "input_tokens": 20000,
                "cache_read_tokens": 440000,
            },
        ],
    )
    out = cu._run_hook(
        "agy",
        "PreInvocation",
        {
            "conversationId": "c-literal-nudge",
            "transcriptPath": str(tp),
            "artifactDirectoryPath": str(tmp_path),
            "lastUserInput": "even-if-non-empty",
        },
    )
    assert out == {}
