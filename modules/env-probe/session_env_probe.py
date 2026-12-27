#!/usr/bin/env python3
"""Zero-dependency SessionStart + Post-Compaction environment capability probe.

Probes live local CLI tools, Python/Bash PATH shadowing hazards, and workspace
virtual environments using pure filesystem checks (no subprocess spawns).
Injects a compact factual snapshot (~200-250 tokens) so models can choose faster,
cleaner local tools without hardcoding static rules that fossilize into new inertia.

When wired to AGY `PreInvocation` as well as `SessionStart`, it also watches
`transcriptPath` for new `CHECKPOINT` (compaction) steps and automatically
re-injects `<local_env_capabilities>` once per compaction so long sessions do
not become re-blinded after context compaction (with zero Prefix Cache penalty,
since compaction already resets the prefix).

Supports:
  - Antigravity (AGY): `--harness agy [--event SessionStart|PreInvocation]`
  - Codex CLI / Claude Code: `--harness codex` or `--harness claude-code`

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
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Curated non-interactive friction reducers & safety brakes only:
# excludes human TUIs/colorizers (fzf/bat/eza), detour/rewrite tools (sg/ast-grep/yq),
# host-conflicting CLIs (agent-browser on AGY), and destructive infra (rclone).
TOOL_GROUPS: List[Tuple[str, List[str]]] = [
    ("search/nav", ["rg", "fd", "ctags"]),
    ("data/media", ["jq", "sqlite3", "7z", "ffmpeg", "ffprobe"]),
    ("dev/runtime", ["uv", "ruff", "pytest", "git", "gh", "gitleaks", "node", "bun", "pnpm", "cargo", "go", "docker", "rtk"]),
]

UNIX_PROBE_TOOLS = ("awk", "sed", "head", "tail", "wc", "grep", "xargs")
PROBE_TAG = "<local_env_capabilities>"
BROWSER_CKPT_MARKER = "# Browser Session Checkpoint"


def _find_all_on_path(exe_names: Tuple[str, ...]) -> List[str]:
    """Return all matching executables on PATH in resolution order (deduplicated)."""
    path_env = os.environ.get("PATH", "")
    seen = set()
    found: List[str] = []
    for raw_dir in path_env.split(os.pathsep):
        d = raw_dir.strip().strip('"')
        if not d:
            continue
        for name in exe_names:
            cand = os.path.join(d, name)
            if os.path.isfile(cand):
                norm = os.path.normcase(os.path.abspath(cand))
                if norm not in seen:
                    seen.add(norm)
                    found.append(os.path.abspath(cand))
    return found


def _probe_fast_clis() -> List[str]:
    """Return compact 'group: tool1, tool2' lines for actually installed CLIs."""
    lines: List[str] = []
    for label, names in TOOL_GROUPS:
        present: List[str] = []
        for n in names:
            if shutil.which(n):
                present.append(n)
        if present:
            lines.append(f"- {label}: {', '.join(present)}")
    return lines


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
                uv_hint = " (or `uv`)" if shutil.which("uv") else ""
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
    git_exe = shutil.which("git")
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


def _build_probe_text(cwd: str) -> str:
    lines: List[str] = [
        PROBE_TAG,
        "Live SessionStart toolchain probe (factual local capabilities -- not rigid rules; pick whatever is fastest and cleanest for the task):",
    ]

    cli_lines = _probe_fast_clis()
    if cli_lines:
        lines.append("- Native CLIs verified on PATH (usable directly in run_command):")
        for cl in cli_lines:
            lines.append("  " + cl)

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
    args, _ = parser.parse_known_args()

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
