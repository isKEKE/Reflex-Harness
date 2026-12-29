"""Unit tests for modules/env-probe/session_env_probe.py CLI curation,
WindowsApps 0-byte alias filtering, and L0 Push + L1 Pull non-PATH discovery.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "modules" / "env-probe"))

import session_env_probe as sep  # noqa: E402


def _all_probed_tools() -> set[str]:
    return {tool for _, tools in sep.TOOL_GROUPS for tool in tools}


def _all_non_path_l0_tools() -> set[str]:
    names: set[str] = set()
    for tid, win_exes, posix_exes, _ in sep.NON_PATH_L0_WHITELIST:
        names.add(tid.lower())
        for exe in (*win_exes, *posix_exes):
            names.add(exe.lower())
            names.add(Path(exe).stem.lower())
    return names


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


def test_tool_groups_and_non_path_whitelist_exclude_forbidden_tools() -> None:
    forbidden = {
        "sg",
        "ast-grep",
        "fzf",
        "bat",
        "eza",
        "lazygit",
        "yq",
        "es",
        "es.exe",
        "yt-dlp",
        "markitdown",
        "magick",
        "duckdb",
        "rclone",
        "agent-browser",
        "pwsh",
    }
    assert _all_probed_tools().isdisjoint(forbidden)
    assert _all_non_path_l0_tools().isdisjoint(forbidden)
    assert forbidden.issubset(sep.FORBIDDEN_TOOLS)


def test_probe_fast_clis_preserves_deterministic_group_order() -> None:
    fake_installed = {"gitleaks", "7z", "fd", "rg", "jq", "uv"}

    def fake_which(name: str, path: str | None = None) -> str | None:
        return f"/usr/bin/{name}" if name in fake_installed else None

    with mock.patch.object(sep.shutil, "which", side_effect=fake_which):
        lines = sep._probe_fast_clis()

    assert lines == [
        "- search/nav: rg, fd",
        "- data/media: jq, 7z",
        "- dev/runtime: uv, gitleaks",
    ]


def test_windowsapps_zero_byte_alias_filtered_and_falls_through(tmp_path: Path, monkeypatch) -> None:
    winapps = tmp_path / "Microsoft" / "WindowsApps"
    real_bin = tmp_path / "RealBin"
    winapps.mkdir(parents=True)
    real_bin.mkdir(parents=True)

    # 1. Pure 0-byte WindowsApps stub with no real binary anywhere -> filtered out
    fake_only = winapps / "jq.exe"
    fake_only.write_bytes(b"")
    assert sep._is_windowsapps_zero_byte_alias(str(fake_only)) is True

    # 2. 0-byte WindowsApps stub shadowed ahead of a real non-zero binary -> falls through to real binary
    fake_rg = winapps / "rg.exe"
    fake_rg.write_bytes(b"")
    real_rg = real_bin / "rg.exe"
    real_rg.write_bytes(b"MZ-real-binary-bytes")
    assert sep._is_windowsapps_zero_byte_alias(str(real_rg)) is False

    # 3. Non-zero file inside WindowsApps is NOT treated as a 0-byte fake alias
    nonzero_wa = winapps / "realtool.exe"
    nonzero_wa.write_bytes(b"MZ-nonzero")
    assert sep._is_windowsapps_zero_byte_alias(str(nonzero_wa)) is False

    # 3b. Mixed forward/back slashes under WindowsApps still detected
    mixed_slash = str(fake_only).replace("\\", "/")
    assert sep._is_windowsapps_zero_byte_alias(mixed_slash) is True

    # 3c. Ancestor directory named WindowsApps with nested subdir is NOT treated as direct WindowsApps alias
    nested_real = winapps / "NestedRealBin" / "tool.exe"
    nested_real.parent.mkdir(parents=True)
    nested_real.write_bytes(b"")
    assert sep._is_windowsapps_zero_byte_alias(str(nested_real)) is False

    # 3d. Unreadable / missing path directly inside WindowsApps fails closed (returns True)
    missing_wa = winapps / "dangling.exe"
    assert sep._is_windowsapps_zero_byte_alias(str(missing_wa)) is True

    # 4. 0-byte stub in WindowsApps vs real python.exe in _find_all_on_path
    fake_py = winapps / "python.exe"
    fake_py.write_bytes(b"")
    real_py = real_bin / "python.exe"
    real_py.write_bytes(b"MZ-real-python")

    monkeypatch.setenv("PATH", f"{winapps}{os.pathsep}{real_bin}")
    if sys.platform == "win32":
        assert sep._which_real("jq") is None
        resolved_rg = sep._which_real("rg")
        assert resolved_rg is not None
        assert Path(resolved_rg).resolve() == real_rg.resolve()

    py_hits = sep._find_all_on_path(("python.exe",))
    assert len(py_hits) == 1
    assert Path(py_hits[0]).resolve() == real_py.resolve()


def test_non_path_l0_push_and_l1_pull_discovery(tmp_path: Path, monkeypatch) -> None:
    apps_root = tmp_path / "Apps"
    # Whitelisted non-PATH tools
    blender_exe = apps_root / "Blender" / "blender-5.3.1-windows-x64" / ("blender.exe" if sys.platform == "win32" else "blender")
    blender_exe.parent.mkdir(parents=True)
    blender_exe.write_bytes(b"binary-blender")

    tess_exe = apps_root / "tesseract" / ("tesseract.exe" if sys.platform == "win32" else "tesseract")
    tess_exe.parent.mkdir(parents=True)
    tess_exe.write_bytes(b"binary-tesseract")

    # Forbidden tools present on disk must NEVER appear in L0 Push
    for bad_dir, bad_bin in [
        ("Everything", "es.exe"),
        ("yt-dlp", "yt-dlp.exe"),
        ("markitdown", "markitdown.exe"),
        ("ast-grep", "ast-grep.exe"),
        ("ImageMagick", "magick.exe"),
        ("duckdb", "duckdb.exe"),
        ("PowerShell7", "pwsh.exe"),
        ("lazygit", "lazygit.exe"),
    ]:
        p = apps_root / bad_dir / bad_bin
        p.parent.mkdir(parents=True)
        p.write_bytes(b"binary-forbidden")

    # Ordinary GUI app goes to L1 Pull inventory only (not L0 Push)
    (apps_root / "SomeGuiApp").mkdir(parents=True)

    inv_file = tmp_path / "cache" / "tool_inventory.json"
    monkeypatch.setenv("ENV_PROBE_SCAN_ROOTS", str(apps_root))
    monkeypatch.setenv("ENV_PROBE_INVENTORY_PATH", str(inv_file))

    with mock.patch.object(sep, "_which_real", side_effect=lambda n: f"/bin/{n}" if n in ("rg", "git") else None):
        text = sep._build_probe_text(str(tmp_path), refresh_inventory=True)

    # L0 Push includes curated non-PATH tools only
    assert "- Non-PATH headless/CLI tools (L0):" in text
    assert f"blender (`{blender_exe.resolve()}`)" in text or "blender (`" in text
    assert "tesseract (`" in text
    # Forbidden tools never leak into prompt
    for bad in ("es.exe", "yt-dlp", "markitdown", "ast-grep", "magick", "duckdb", "pwsh", "lazygit", "SomeGuiApp"):
        assert bad not in text

    # L1 Pull pointer emitted and inventory JSON written with full app list
    assert "- Local app inventory (L1 Pull, read only on demand):" in text
    assert str(inv_file) in text
    assert inv_file.is_file()

    inv_data = json.loads(inv_file.read_text(encoding="utf-8"))
    assert inv_data["schema_version"] == 1
    assert set(inv_data["non_path_l0_tools"].keys()) == {"blender", "tesseract"}
    app_names = {entry["name"] for entry in inv_data["installed_apps"]}
    assert "SomeGuiApp" in app_names
    assert "Blender" in app_names

    # Determinism & strict token budget delta check
    with mock.patch.object(sep, "_which_real", side_effect=lambda n: f"/bin/{n}" if n in ("rg", "git") else None):
        text2 = sep._build_probe_text(str(tmp_path), refresh_inventory=False)
    assert text == text2
    assert "\r" not in text

    # Measure token delta vs empty scan roots: strictly bounded (<= 150 tokens)
    monkeypatch.setenv("ENV_PROBE_SCAN_ROOTS", "")
    with mock.patch.object(sep, "_which_real", side_effect=lambda n: f"/bin/{n}" if n in ("rg", "git") else None):
        base_text = sep._build_probe_text(str(tmp_path), refresh_inventory=False)
    delta_tokens = (len(text) - len(base_text)) // 4
    assert 0 < delta_tokens <= 150


def test_non_path_l0_deduplicates_tools_already_on_path_and_caps_count(tmp_path: Path, monkeypatch) -> None:
    apps_root = tmp_path / "Apps"
    is_win = sys.platform == "win32"
    for tid, win_exes, posix_exes, prefixes in sep.NON_PATH_L0_WHITELIST:
        exes = win_exes if is_win else posix_exes
        if not exes:
            continue
        p = apps_root / prefixes[0] / exes[0]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"binary")

    # Simulate blender already on PATH -> must be skipped from non-PATH L0 list
    with mock.patch.object(sep, "_which_real", side_effect=lambda n: "/usr/bin/blender" if "blender" in n.lower() else None):
        monkeypatch.setenv("ENV_PROBE_SCAN_ROOTS", str(apps_root))
        found = sep._probe_non_path_l0_tools([apps_root])

    found_ids = [tid for tid, _ in found]
    assert "blender" not in found_ids
    assert len(found) <= sep.MAX_L0_NON_PATH_TOOLS


def test_session_start_cli_dry_run_emits_agy_payload(tmp_path: Path) -> None:
    script = REPO_ROOT / "modules" / "env-probe" / "session_env_probe.py"
    env = os.environ.copy()
    env["ENV_PROBE_INVENTORY_PATH"] = str(tmp_path / "inv.json")
    proc = subprocess.run(
        [sys.executable, str(script), "--harness", "agy", "--event", "SessionStart"],
        input=json.dumps({"hookEventName": "SessionStart", "cwd": str(REPO_ROOT)}),
        env=env,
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
    assert "\r" not in msg
