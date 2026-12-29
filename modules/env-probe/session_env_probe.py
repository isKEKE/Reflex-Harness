#!/usr/bin/env python3
"""Zero-dependency SessionStart + Post-Compaction environment capability probe.

Probes live local CLI tools, Windows 0-byte WindowsApps alias filtering,
tiered non-PATH tool discovery (L0 Push curated headless/CLI whitelist + L1 Pull
on-demand local inventory), Python/Bash PATH shadowing hazards, and workspace
virtual environments using pure filesystem checks (no subprocess spawns).

Injects a compact, byte-for-byte deterministic factual snapshot (~220-320 tokens)
so models can choose faster, cleaner local tools without hardcoding static rules
that fossilize into new inertia.

When wired to AGY `PreInvocation` as well as `SessionStart`, it also watches
`transcriptPath` for new `CHECKPOINT` (compaction) steps and automatically
re-injects `<local_env_capabilities>` once per compaction so long sessions do
not become re-blinded after context compaction (with zero Prefix Cache penalty,
since compaction already resets the prefix).

Supports:
  - Antigravity (AGY): `--harness agy [--event SessionStart|PreInvocation]`
  - Codex CLI / Claude Code: `--harness codex` or `--harness claude-code`
  - Offline inspection: `--inspect` / `--refresh-inventory`

Usage:
  python session_env_probe.py --harness agy --event SessionStart
  python session_env_probe.py --harness agy --event PreInvocation
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Curated non-interactive friction reducers & safety brakes only:
# excludes human TUIs/colorizers (fzf/bat/eza/lazygit), detour/rewrite tools
# (sg/ast-grep/yq/yt-dlp/markitdown/magick/duckdb), shell overrides (pwsh),
# Everything CLI (es.exe), host-conflicting CLIs (agent-browser on AGY),
# and destructive infra (rclone).
TOOL_GROUPS: List[Tuple[str, List[str]]] = [
    ("search/nav", ["rg", "fd", "ctags"]),
    ("data/media", ["jq", "sqlite3", "7z", "ffmpeg", "ffprobe"]),
    ("dev/runtime", ["uv", "ruff", "pytest", "git", "gh", "gitleaks", "node", "bun", "pnpm", "cargo", "go", "docker", "rtk"]),
]

# Explicit denylist: never promoted into PATH probe or non-PATH L0 Push whitelist.
FORBIDDEN_TOOLS = frozenset({
    "es",
    "es.exe",
    "yt-dlp",
    "markitdown",
    "ast-grep",
    "sg",
    "magick",
    "duckdb",
    "pwsh",
    "lazygit",
    "fzf",
    "bat",
    "eza",
    "yq",
    "delta",
    "zoxide",
    "rclone",
    "agent-browser",
})

# Curated L0 Push whitelist for high-leverage non-PATH headless/CLI tools:
# (tool_id, win_exe_names, posix_exe_names, folder_prefixes)
# Strictly capped at MAX_L0_NON_PATH_TOOLS to keep SessionStart token delta tiny.
NON_PATH_L0_WHITELIST: List[Tuple[str, Tuple[str, ...], Tuple[str, ...], Tuple[str, ...]]] = [
    ("blender", ("blender.exe",), ("blender",), ("blender",)),
    ("tesseract", ("tesseract.exe",), ("tesseract",), ("tesseract",)),
    ("drawio", ("draw.io.exe", "drawio.exe"), ("drawio",), ("draw.io", "drawio")),
    ("autohotkey", ("AutoHotkey64.exe", "AutoHotkeyU64.exe", "AutoHotkey.exe"), (), ("autohotkey",)),
    ("pandoc", ("pandoc.exe",), ("pandoc",), ("pandoc",)),
    ("graphviz", ("dot.exe",), ("dot",), ("graphviz",)),
    ("cmake", ("cmake.exe",), ("cmake",), ("cmake",)),
    ("adb", ("adb.exe",), ("adb",), ("scrcpy", "platform-tools", "android")),
    ("scrcpy", ("scrcpy.exe",), ("scrcpy",), ("scrcpy",)),
    ("ollama", ("ollama.exe",), ("ollama",), ("ollama",)),
]
MAX_L0_NON_PATH_TOOLS = 6
INVENTORY_TTL_SECONDS = 24 * 3600

# System boilerplate directories omitted from L1 Pull app inventory
_INVENTORY_NOISE_DIRS = frozenset({
    "application verifier",
    "common files",
    "internet explorer",
    "microsoft update health tools",
    "modifiablewindowsapps",
    "msbuild",
    "reference assemblies",
    "ruxim",
    "uninstall information",
    "windows defender",
    "windows defender advanced threat protection",
    "windows mail",
    "windows media player",
    "windows multimedia platform",
    "windows nt",
    "windows photo viewer",
    "windows portable devices",
    "windows security",
    "windowspowershell",
})

# Path fragments disqualified from dynamic sibling-root inference
_NON_USER_APP_ROOT_MARKERS = (
    "windows",
    "system32",
    "winget",
    "windowsapps",
    "appdata",
    "anaconda",
    "miniconda",
    "python",
    "cargo",
    "npm",
    "scoop",
    "chocolatey",
    "programdata",
)

UNIX_PROBE_TOOLS = ("awk", "sed", "head", "tail", "wc", "grep", "xargs")
PROBE_TAG = "<local_env_capabilities>"
BROWSER_CKPT_MARKER = "# Browser Session Checkpoint"


def _is_windowsapps_zero_byte_alias(path: str) -> bool:
    """Return True for Windows 0-byte AppExecutionAliases directly under WindowsApps."""
    if not path:
        return False
    abs_p = os.path.abspath(path.replace("/", os.sep))
    parent = os.path.basename(os.path.dirname(abs_p))
    if parent.lower() != "windowsapps":
        return False
    try:
        return os.path.getsize(abs_p) == 0
    except OSError:
        return True


def _which_real(name: str) -> Optional[str]:
    """Resolve executable on PATH, skipping Windows 0-byte WindowsApps aliases."""
    hit = shutil.which(name)
    if not hit:
        return None
    if not _is_windowsapps_zero_byte_alias(hit):
        return hit

    # First hit was a 0-byte WindowsApps alias; continue searching remaining PATH dirs.
    bad_dir = os.path.normcase(os.path.abspath(os.path.dirname(hit)))
    filtered_dirs = []
    for raw_d in os.environ.get("PATH", "").split(os.pathsep):
        d = raw_d.strip().strip('"')
        if not d:
            continue
        if os.path.normcase(os.path.abspath(d)) == bad_dir:
            continue
        if os.path.basename(os.path.normpath(d)).lower() == "windowsapps":
            continue
        filtered_dirs.append(d)
    if not filtered_dirs:
        return None
    retry = shutil.which(name, path=os.pathsep.join(filtered_dirs))
    if retry and _is_windowsapps_zero_byte_alias(retry):
        return None
    return retry


def _find_all_on_path(exe_names: Tuple[str, ...]) -> List[str]:
    """Return all real matching executables on PATH in resolution order (deduplicated)."""
    path_env = os.environ.get("PATH", "")
    seen = set()
    found: List[str] = []
    for raw_dir in path_env.split(os.pathsep):
        d = raw_dir.strip().strip('"')
        if not d:
            continue
        for name in exe_names:
            cand = os.path.join(d, name)
            if os.path.isfile(cand) and not _is_windowsapps_zero_byte_alias(cand):
                norm = os.path.normcase(os.path.abspath(cand))
                if norm not in seen:
                    seen.add(norm)
                    found.append(os.path.abspath(cand))
    return found


def _probe_fast_clis_detailed() -> Tuple[List[str], Dict[str, List[str]]]:
    """Return compact 'group: tool1, tool2' lines and structured dict for installed PATH CLIs."""
    lines: List[str] = []
    found_map: Dict[str, List[str]] = {}
    for label, names in TOOL_GROUPS:
        present: List[str] = []
        for n in names:
            if n.lower() in FORBIDDEN_TOOLS:
                continue
            if _which_real(n):
                present.append(n)
        if present:
            lines.append(f"- {label}: {', '.join(present)}")
            found_map[label] = present
    return lines, found_map


def _probe_fast_clis() -> List[str]:
    """Return compact 'group: tool1, tool2' lines for actually installed CLIs."""
    lines, _ = _probe_fast_clis_detailed()
    return lines


def _load_optional_config() -> Dict[str, Any]:
    """Load optional env_probe_config.json for user-defined scan_roots."""
    candidates: List[Path] = []
    env_cfg = os.environ.get("ENV_PROBE_CONFIG", "").strip()
    if env_cfg:
        candidates.append(Path(env_cfg))
    candidates.extend([
        Path(__file__).resolve().parent / "env_probe_config.json",
        Path.home() / ".gemini" / "config" / "env-probe" / "config.json",
    ])
    for cand in candidates:
        try:
            if cand.is_file():
                obj = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(obj, dict):
                    return obj
        except Exception:
            continue
    return {}


def _infer_sibling_app_roots() -> List[Path]:
    """Infer user software roots from installed PATH tool locations (portable, zero hardcoded paths)."""
    inferred: List[Path] = []
    if sys.platform != "win32":
        return inferred

    probe_anchors = ("git", "node", "ffmpeg", "ollama")
    bin_leaf_dirs = {"bin", "cmd", "scripts", "cli"}
    for name in probe_anchors:
        hit = _which_real(name)
        if not hit:
            continue
        p = Path(hit)
        # If binary lives under <root>/<app>/bin|cmd/tool.exe -> software root is parents[2]
        # Otherwise (<root>/<app>/tool.exe) -> software root is parents[1]
        parent_name = p.parent.name.lower()
        target_idx = 2 if parent_name in bin_leaf_dirs else 1
        if len(p.parents) <= target_idx:
            continue
        cand = p.parents[target_idx]
        # Require at least <drive>/<folder>, never bare drive root
        if len(cand.parts) < 2:
            continue
        low = str(cand).replace("/", "\\").lower()
        if any(m in low for m in _NON_USER_APP_ROOT_MARKERS):
            continue
        if "\\users\\" in low and "\\programs" not in low:
            continue
        if cand.is_dir():
            inferred.append(cand)
    return inferred


def _discover_scan_roots() -> List[Path]:
    """Return deduplicated, deterministic list of local software scan roots."""
    raw_roots: List[Path] = []

    if "ENV_PROBE_SCAN_ROOTS" in os.environ:
        env_val = os.environ.get("ENV_PROBE_SCAN_ROOTS", "").strip()
        if env_val:
            for item in env_val.split(os.pathsep):
                s = item.strip().strip('"')
                if s:
                    raw_roots.append(Path(s))
    else:
        cfg = _load_optional_config()
        for item in cfg.get("scan_roots") or []:
            if isinstance(item, str) and item.strip():
                raw_roots.append(Path(item.strip()))

        if sys.platform == "win32":
            for env_key in ("ProgramFiles", "ProgramFiles(x86)"):
                val = os.environ.get(env_key, "").strip()
                if val:
                    raw_roots.append(Path(val))
            local_app = os.environ.get("LOCALAPPDATA", "").strip()
            if local_app:
                raw_roots.append(Path(local_app) / "Programs")
            raw_roots.append(Path("C:/opt/apps"))
            raw_roots.extend(_infer_sibling_app_roots())
        else:
            raw_roots.extend([
                Path("/opt"),
                Path("/usr/local/opt"),
                Path.home() / "Applications",
                Path.home() / ".local" / "opt",
            ])

    seen = set()
    result: List[Path] = []
    for root in raw_roots:
        try:
            if not root.is_dir():
                continue
            norm = os.path.normcase(os.path.abspath(str(root)))
            if norm not in seen:
                seen.add(norm)
                result.append(Path(os.path.abspath(str(root))))
        except OSError:
            continue
    return result


def _lookup_win_app_path(exe_name: str) -> Optional[str]:
    """Read-only Windows Registry App Paths lookup for a single executable name."""
    if sys.platform != "win32" or "ENV_PROBE_SCAN_ROOTS" in os.environ:
        return None
    try:
        import winreg  # stdlib on Windows
    except ImportError:
        return None

    subkey = f"SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\{exe_name}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, subkey) as key:
                val, _ = winreg.QueryValueEx(key, "")
                if isinstance(val, str):
                    cleaned = val.strip().strip('"')
                    if cleaned and os.path.isfile(cleaned) and not _is_windowsapps_zero_byte_alias(cleaned):
                        return os.path.abspath(cleaned)
        except OSError:
            continue
    return None


def _match_exe_in_dir(base_dir: Path, exe_names: Sequence[str]) -> Optional[str]:
    """Search a single app directory at strictly bounded depth (<=2) for exe_names."""
    # Direct, bin/, v2/ candidates
    direct_dirs = (base_dir, base_dir / "bin", base_dir / "v2")
    for d in direct_dirs:
        for exe in exe_names:
            cand = d / exe
            try:
                if cand.is_file() and not _is_windowsapps_zero_byte_alias(str(cand)):
                    return os.path.abspath(str(cand))
            except OSError:
                continue

    # 1-level versioned subfolder (e.g. Blender/blender-5.3.1-windows-x64/blender.exe)
    try:
        children = sorted(
            (c for c in base_dir.iterdir() if c.is_dir() and not c.name.startswith(".")),
            key=lambda p: p.name.lower(),
            reverse=True,
        )
    except OSError:
        return None

    for child in children[:12]:
        for sub in (child, child / "bin"):
            for exe in exe_names:
                cand = sub / exe
                try:
                    if cand.is_file() and not _is_windowsapps_zero_byte_alias(str(cand)):
                        return os.path.abspath(str(cand))
                except OSError:
                    continue
    return None


def _probe_non_path_l0_tools(
    scan_roots: Sequence[Path],
) -> List[Tuple[str, str]]:
    """Discover curated high-leverage headless/CLI tools installed outside PATH (L0 Push).

    Returns deterministic list of (tool_id, abs_exe_path), capped at MAX_L0_NON_PATH_TOOLS.
    Tools already on PATH or listed in FORBIDDEN_TOOLS are never emitted.
    """
    is_win = sys.platform == "win32"
    discovered: List[Tuple[str, str]] = []

    # Cache top-level subdirectories per root once for <10 ms total runtime
    root_subdirs: List[Tuple[Path, List[Path]]] = []
    for root in scan_roots:
        try:
            subs = sorted(
                (p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")),
                key=lambda p: p.name.lower(),
            )
            root_subdirs.append((root, subs))
        except OSError:
            continue

    for tool_id, win_exes, posix_exes, dir_prefixes in NON_PATH_L0_WHITELIST:
        if len(discovered) >= MAX_L0_NON_PATH_TOOLS:
            break
        if tool_id.lower() in FORBIDDEN_TOOLS:
            continue
        exe_names = win_exes if is_win else posix_exes
        if not exe_names:
            continue
        if any(e.lower() in FORBIDDEN_TOOLS for e in exe_names):
            continue

        # Skip if already reachable directly on PATH (no redundant L0 tokens)
        if _which_real(tool_id) or any(_which_real(e) for e in exe_names):
            continue

        found_path: Optional[str] = None
        for exe in exe_names:
            reg_hit = _lookup_win_app_path(exe)
            if reg_hit:
                found_path = reg_hit
                break

        if not found_path:
            for root, subs in root_subdirs:
                # Direct binary under root
                for exe in exe_names:
                    cand = root / exe
                    try:
                        if cand.is_file() and not _is_windowsapps_zero_byte_alias(str(cand)):
                            found_path = os.path.abspath(str(cand))
                            break
                    except OSError:
                        continue
                if found_path:
                    break

                # Matching app directories under root
                for sub in subs:
                    sub_l = sub.name.lower()
                    if any(pref in sub_l for pref in dir_prefixes):
                        hit = _match_exe_in_dir(sub, exe_names)
                        if hit:
                            found_path = hit
                            break
                if found_path:
                    break

        if found_path:
            discovered.append((tool_id, found_path))

    return discovered


def _resolve_inventory_path() -> Path:
    """Resolve deterministic path for L1 Pull local software inventory JSON."""
    env_p = os.environ.get("ENV_PROBE_INVENTORY_PATH", "").strip()
    if env_p:
        return Path(env_p)
    xdg_cache = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg_cache:
        return Path(xdg_cache) / "reflex-harness" / "tool_inventory.json"
    return Path.home() / ".cache" / "reflex-harness" / "tool_inventory.json"


def _build_l1_inventory(
    scan_roots: Sequence[Path],
    path_tools: Dict[str, List[str]],
    non_path_l0: Sequence[Tuple[str, str]],
) -> Dict[str, Any]:
    """Build deterministic L1 Pull local software inventory (0 permanent prompt tokens)."""
    apps: List[Dict[str, str]] = []
    seen_dirs = set()
    for root in scan_roots:
        try:
            entries = sorted(
                (p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")),
                key=lambda p: p.name.lower(),
            )
        except OSError:
            continue
        for d in entries:
            if d.name.lower() in _INVENTORY_NOISE_DIRS:
                continue
            abs_d = os.path.abspath(str(d))
            norm = os.path.normcase(abs_d)
            if norm in seen_dirs:
                continue
            seen_dirs.add(norm)
            apps.append({"name": d.name, "dir": abs_d})

    apps.sort(key=lambda item: (item["name"].lower(), item["dir"].lower()))
    return {
        "schema_version": 1,
        "scan_roots": [str(r) for r in scan_roots],
        "path_tools": path_tools,
        "non_path_l0_tools": {k: v for k, v in non_path_l0},
        "installed_apps_count": len(apps),
        "installed_apps": apps,
    }


def _ensure_l1_inventory(
    inv_path: Path,
    scan_roots: Sequence[Path],
    path_tools: Dict[str, List[str]],
    non_path_l0: Sequence[Tuple[str, str]],
    force: bool = False,
) -> Optional[Path]:
    """Lazily write/refresh L1 Pull inventory JSON (TTL 24h) and return path if usable."""
    if not scan_roots and not non_path_l0:
        return None
    if os.environ.get("ENV_PROBE_DISABLE_INVENTORY_WRITE") == "1":
        return inv_path if inv_path.is_file() else None

    needs_write = force
    if not needs_write:
        try:
            if not inv_path.is_file():
                needs_write = True
            elif (time.time() - inv_path.stat().st_mtime) > INVENTORY_TTL_SECONDS:
                needs_write = True
        except OSError:
            needs_write = True

    if needs_write:
        payload = _build_l1_inventory(scan_roots, path_tools, non_path_l0)
        if not payload["installed_apps"] and not payload["non_path_l0_tools"]:
            return None
        try:
            inv_path.parent.mkdir(parents=True, exist_ok=True)
            inv_path.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except OSError:
            return inv_path if inv_path.is_file() else None

    return inv_path if inv_path.is_file() else None


def _probe_python_shadowing(cwd: str) -> Optional[str]:
    """Detect workspace venvs and Windows MSYS2/MinGW Python PATH shadowing."""
    pythons = (
        _find_all_on_path(("python.exe",))
        if sys.platform == "win32"
        else _find_all_on_path(("python3", "python"))
    )
    real_pythons = [p for p in pythons if "windowsapps" not in p.lower()]
    parts: List[str] = []

    if cwd:
        venv_candidates = [
            Path(cwd) / ".venv" / "Scripts" / "python.exe",
            Path(cwd) / "venv" / "Scripts" / "python.exe",
            Path(cwd) / ".venv" / "bin" / "python",
            Path(cwd) / "venv" / "bin" / "python",
        ]
        for vc in venv_candidates:
            if vc.is_file():
                parts.append(f"workspace venv: `{vc}`")
                break

    if sys.platform == "win32" and len(real_pythons) >= 2:
        first = real_pythons[0]
        first_l = first.lower()
        if "msys" in first_l or "mingw" in first_l:
            fuller = next(
                (p for p in real_pythons[1:] if "msys" not in p.lower() and "mingw" not in p.lower()),
                None,
            )
            if fuller:
                uv_hint = " (or `uv`)" if _which_real("uv") else ""
                parts.append(
                    f"bare `python` resolves to MSYS2 (`{first}`, minimal packages & may lack Windows TLS certs); "
                    f"fuller Python is at `{fuller}`{uv_hint}"
                )

    if not parts:
        return None
    return "- Python: " + "; ".join(parts)


def _probe_git_bash() -> Optional[str]:
    """Locate Git Bash and its Unix utilities on Windows, noting WSL bash shadowing."""
    if sys.platform != "win32":
        return None

    git_bash: Optional[Path] = None
    git_usr_bin: Optional[Path] = None

    candidates: List[Path] = []
    git_exe = _which_real("git")
    if git_exe:
        gp = Path(git_exe).resolve()
        git_root = gp.parent.parent
        candidates.append(git_root / "bin" / "bash.exe")
    candidates.extend([
        Path(r"C:\Program Files\Git\bin\bash.exe"),
        Path(r"C:\Program Files (x86)\Git\bin\bash.exe"),
    ])

    for cand in candidates:
        if cand.is_file():
            git_bash = cand
            ub = cand.parent.parent / "usr" / "bin"
            if ub.is_dir():
                git_usr_bin = ub
            break

    if not git_bash:
        return None

    unix_tools = []
    if git_usr_bin:
        unix_tools = [t for t in UNIX_PROBE_TOOLS if (git_usr_bin / f"{t}.exe").is_file()]

    bashes = _find_all_on_path(("bash.exe",))
    wsl_shadow = bool(bashes and "system32" in bashes[0].lower())
    shadow_note = "bare `bash` resolves to WSL; " if wsl_shadow else ""
    tools_note = f" (Unix utils `{', '.join(unix_tools)}` in `{git_usr_bin}`)" if unix_tools else ""
    return f"- Unix shell: {shadow_note}Git Bash is at `{git_bash}`{tools_note}"


def _build_probe_text(cwd: str, refresh_inventory: bool = False) -> str:
    lines: List[str] = [
        PROBE_TAG,
        "Live SessionStart toolchain probe (factual local capabilities -- not rigid rules; pick whatever is fastest and cleanest for the task):",
    ]

    cli_lines, path_tools = _probe_fast_clis_detailed()
    if cli_lines:
        lines.append("- Native CLIs verified on PATH (usable directly in run_command):")
        for cl in cli_lines:
            lines.append("  " + cl)

    scan_roots = _discover_scan_roots()
    non_path_l0 = _probe_non_path_l0_tools(scan_roots)
    if non_path_l0:
        formatted = ", ".join(f"{tid} (`{exe}`)" for tid, exe in non_path_l0)
        lines.append(f"- Non-PATH headless/CLI tools (L0): {formatted}")

    inv_path = _ensure_l1_inventory(
        _resolve_inventory_path(),
        scan_roots,
        path_tools,
        non_path_l0,
        force=refresh_inventory,
    )
    if inv_path is not None:
        lines.append(
            f"- Local app inventory (L1 Pull, read only on demand): `{inv_path}`"
        )

    if sys.platform == "win32":
        lines.append(
            "- Shell note (Windows PowerShell 5.1, UTF-8): native CLIs above (e.g. `rg`, `jq`) work directly without switching shells; "
            "for multi-line Python snippets, single-quoted here-string (`@' ... '@ | python -`) avoids PS 5.1 quote-stripping issues seen with `python -c \"...\"`."
        )

    py_line = _probe_python_shadowing(cwd)
    if py_line:
        lines.append(py_line)

    bash_line = _probe_git_bash()
    if bash_line:
        lines.append(bash_line)

    lines.append("</local_env_capabilities>")
    return "\n".join(lines)


def _state_file_path(data: Dict[str, Any]) -> Path:
    art_dir = str(data.get("artifactDirectoryPath") or "").strip()
    if art_dir:
        return Path(art_dir) / "scratch" / ".env_probe_state.json"
    return Path(tempfile.gettempdir()) / "reflex-harness-env-probe-state.json"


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
        # Keep bounded if falling back to shared temp file
        if len(state) > 120:
            keys = list(state.keys())[-120:]
            state = {k: state[k] for k in keys}
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _find_unrecovered_checkpoint(transcript_path: str) -> Optional[int]:
    """Return latest CHECKPOINT step_index if probe is missing after it, else None.

    Uses a fast raw-byte pre-check on the compact `transcript.jsonl` (when given
    `transcript_full.jsonl`) so normal sessions with zero compactions return
    None in <1 ms without JSON parsing.
    """
    if not transcript_path:
        return None
    p = Path(transcript_path)
    if p.name.lower() == "transcript_full.jsonl":
        compact = p.with_name("transcript.jsonl")
        try:
            if compact.is_file():
                p = compact
        except OSError:
            pass
    if not p.is_file():
        return None

    try:
        raw = p.read_bytes()
    except OSError:
        return None

    # Fast path: 95%+ of sessions have zero compactions
    if b'"CHECKPOINT"' not in raw:
        return None

    lines = raw.splitlines()
    last_ckpt_idx: Optional[int] = None
    last_ckpt_step: Optional[int] = None

    for idx in range(len(lines) - 1, -1, -1):
        ln = lines[idx]
        if b'"CHECKPOINT"' not in ln:
            continue
        try:
            obj = json.loads(ln.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get("type") == "CHECKPOINT":
            if BROWSER_CKPT_MARKER in str(obj.get("content") or ""):
                return None
            last_ckpt_idx = idx
            step_val = obj.get("step_index")
            last_ckpt_step = (
                int(step_val)
                if isinstance(step_val, int) and not isinstance(step_val, bool)
                else idx
            )
            break

    if last_ckpt_idx is None or last_ckpt_step is None:
        return None

    # Verify whether a SYSTEM_MESSAGE after the last CHECKPOINT already re-injected the probe
    tag_bytes = PROBE_TAG.encode("utf-8")
    for ln in lines[last_ckpt_idx + 1 :]:
        if tag_bytes not in ln or b'"SYSTEM_MESSAGE"' not in ln:
            continue
        try:
            obj = json.loads(ln.decode("utf-8", errors="replace"))
        except Exception:
            continue
        if (
            isinstance(obj, dict)
            and obj.get("type") == "SYSTEM_MESSAGE"
            and PROBE_TAG in str(obj.get("content") or "")
        ):
            return None

    return last_ckpt_step


def _should_reinject_post_compaction(data: Dict[str, Any]) -> bool:
    """Return True once after each new CHECKPOINT compaction step."""
    transcript_path = str(data.get("transcriptPath") or data.get("transcript_path") or "")
    ckpt_step = _find_unrecovered_checkpoint(transcript_path)
    if ckpt_step is None:
        return False

    conv_id = str(data.get("conversationId") or data.get("sessionId") or "default")
    st_path = _state_file_path(data)
    state = _load_state(st_path)
    prev_step = state.get(conv_id)
    if isinstance(prev_step, int) and prev_step >= ckpt_step:
        return False

    state[conv_id] = ckpt_step
    _save_state(st_path, state)
    return True


def _format_output(harness: str, event: str, text: str) -> Dict[str, Any]:
    if harness == "agy":
        return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
    return {
        "hookSpecificOutput": {
            "hookEventName": event or "SessionStart",
            "additionalContext": text,
        }
    }


def main() -> None:
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--harness", default="agy", choices=["agy", "codex", "claude-code"])
    parser.add_argument("--event", default="", help="Lifecycle event: SessionStart or PreInvocation")
    parser.add_argument("--inspect", action="store_true", help="Print rendered probe block and token estimate")
    parser.add_argument("--refresh-inventory", action="store_true", help="Force refresh L1 Pull tool inventory JSON")
    args, _ = parser.parse_known_args()

    if args.inspect or args.refresh_inventory:
        text = _build_probe_text(os.getcwd(), refresh_inventory=args.refresh_inventory)
        est_tokens = max(1, len(text) // 4)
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

    event = str(args.event or data.get("hookEventName") or "SessionStart")

    try:
        if event == "PreInvocation":
            if not _should_reinject_post_compaction(data):
                print("{}")
                return
        elif event != "SessionStart":
            print("{}")
            return

        cwd = str(data.get("cwd") or "")
        text = _build_probe_text(cwd)
        out = _format_output(args.harness, event, text)
    except Exception:
        out = {}

    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
