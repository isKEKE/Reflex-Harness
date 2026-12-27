"""Unit tests for modules/env-probe/session_env_probe.py CLI curation and output."""

import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "modules" / "env-probe"))

import session_env_probe as sep  # noqa: E402


def _all_probed_tools() -> set[str]:
    return {tool for _, tools in sep.TOOL_GROUPS for tool in tools}


def test_tool_groups_include_curated_exoskeleton() -> None:
    probed = _all_probed_tools()
    expected = {
        "rg",
        "fd",
        "jq",
        "sqlite3",
        "7z",
        "ffmpeg",
        "ffprobe",
        "gitleaks",
        "uv",
        "pytest",
        "git",
        "node",
        "bun",
        "cargo",
    }
    assert expected.issubset(probed)


def test_tool_groups_exclude_detours_human_tuis_and_restricted_infra() -> None:
    probed = _all_probed_tools()
    forbidden = {
        "sg",
        "ast-grep",
        "fzf",
        "bat",
        "eza",
        "yq",
        "es",
        "yt-dlp",
        "markitdown",
        "magick",
        "duckdb",
        "rclone",
        "agent-browser",
        "pwsh",
    }
    assert probed.isdisjoint(forbidden)


def test_probe_fast_clis_preserves_deterministic_group_order() -> None:
    fake_installed = {"gitleaks", "7z", "fd", "rg", "jq", "uv"}

    def fake_which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in fake_installed else None

    with mock.patch.object(sep.shutil, "which", side_effect=fake_which):
        lines = sep._probe_fast_clis()

    assert lines == [
        "- search/nav: rg, fd",
        "- data/media: jq, 7z",
        "- dev/runtime: uv, gitleaks",
    ]


def test_session_start_cli_dry_run_emits_agy_payload() -> None:
    script = REPO_ROOT / "modules" / "env-probe" / "session_env_probe.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--harness", "agy", "--event", "SessionStart"],
        input=json.dumps({"hookEventName": "SessionStart", "cwd": str(REPO_ROOT)}),
        text=True,
        capture_output=True,
        encoding="utf-8",
        check=True,
    )
    out = json.loads(proc.stdout.strip())
    steps = out.get("injectSteps") or []
    assert len(steps) == 1
    msg = steps[0]["systemMessage"]["systemMessage"]
    assert msg.startswith("<local_env_capabilities>\n")
    assert msg.endswith("\n</local_env_capabilities>")
