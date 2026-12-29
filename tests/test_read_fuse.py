"""Unit and CLI regression tests for modules/read-fuse/read_fuse.py."""

import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "modules" / "read-fuse" / "read_fuse.py"
sys.path.insert(0, str(REPO_ROOT / "modules" / "read-fuse"))

import read_fuse as rf  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_exact_bytes(path: Path, size: int, line_prefix: str = "2026-01-01 00:00:01 INFO event ") -> Path:
    """Create a text file with exact byte size using LF line endings."""
    chunk = f"{line_prefix}{'x' * 60}\n".encode("utf-8")
    repeats, rem = divmod(size, len(chunk))
    data = chunk * repeats
    if rem:
        if rem == 1:
            data += b"\n"
        else:
            data += (b"a" * (rem - 1)) + b"\n"
    assert len(data) == size
    path.write_bytes(data)
    return path


def _write_lf(path: Path, lines: List[str]) -> Path:
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return path


def _run_cli(args: List[str], stdin_text: Optional[str] = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *args],
        input=stdin_text,
        text=True,
        capture_output=True,
        encoding="utf-8",
        check=True,
    )


def _run_hook(payload: Any) -> Dict[str, Any]:
    raw_in = payload if isinstance(payload, str) else json.dumps(payload)
    proc = _run_cli(["--harness", "agy"], stdin_text=raw_in)
    return json.loads(proc.stdout.strip())


def _build_rich_log(path: Path, total_lines: int = 420) -> Path:
    """Generate a >20 KB timestamped log with 20 distinct templates and error/warn/traceback hits."""
    lines: List[str] = []
    # 12 high-frequency templates (25x each = 300 lines)
    for t_idx in range(12):
        for i in range(25):
            sec = len(lines) % 60
            minute = (len(lines) // 60) % 60
            lines.append(
                f"2026-04-01 10:{minute:02d}:{sec:02d} INFO svc.worker{t_idx:02d}: "
                f"processed batch_id={i} latency_ms={10 + i} payload={'p' * 30}"
            )
    # 5 rare-but-repeated templates (>=2 hits each, 3x each = 15 lines) -> 3 retained in tail_pick
    for r_idx in range(5):
        for i in range(3):
            sec = len(lines) % 60
            minute = (len(lines) // 60) % 60
            lines.append(
                f"2026-04-01 10:{minute:02d}:{sec:02d} NOTICE svc.rare{r_idx:02d}: "
                f"state_transition step={i} detail={'q' * 24}"
            )
    # 3 single-hit templates
    for s_idx in range(3):
        lines.append(
            f"2026-04-01 10:15:{s_idx:02d} DEBUG svc.once{s_idx:02d}: "
            f"one_off_marker token={s_idx} detail={'z' * 20}"
        )
    # Explicit ERROR / WARN / TRACEBACK hits (15 total so > LOG_MAX_ERROR_HITS=12)
    for i in range(6):
        lines.append(f"2026-04-01 10:20:{i:02d} WARN cache.layer: stale entry key=k{i} pad={'w' * 20}")
    for i in range(6):
        lines.append(f"2026-04-01 10:21:{i:02d} ERROR db.pool: connection timeout attempt={i} pad={'e' * 20}")
    lines.append("2026-04-01 10:22:01 Traceback (most recent call last): worker crash")
    lines.append("2026-04-01 10:22:02 ValueError: bad config field Exception: invalid port")
    lines.append("2026-04-01 10:22:03 FATAL runtime: unrecoverable shutdown sequence")

    while len(lines) < total_lines:
        idx = len(lines)
        lines.append(
            f"2026-04-01 10:25:{idx % 60:02d} INFO svc.worker00: "
            f"processed batch_id={idx} latency_ms=5 payload={'p' * 30}"
        )

    _write_lf(path, lines)
    assert path.stat().st_size > rf.LOG_DATA_MAX_BYTES
    return path


# ---------------------------------------------------------------------------
# 1. Track A — Log & Streaming Data (.log/.jsonl/.ndjson/.csv/.tsv/.out/.err)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ext", [".log", ".jsonl", ".ndjson", ".csv", ".tsv", ".out", ".err"])
def test_track_a_log_data_at_and_below_threshold_pass_through(tmp_path: Path, ext: str) -> None:
    below = _write_exact_bytes(tmp_path / f"below{ext}", rf.LOG_DATA_MAX_BYTES - 1)
    exact = _write_exact_bytes(tmp_path / f"exact{ext}", rf.LOG_DATA_MAX_BYTES)
    assert rf.evaluate_file(str(below)) is None
    assert rf.evaluate_file(str(exact)) is None


def test_track_a_log_bare_read_full_profile(tmp_path: Path) -> None:
    log_file = _build_rich_log(tmp_path / "server.log")
    lines = log_file.read_text(encoding="utf-8").splitlines()
    result = rf.evaluate_file(str(log_file))
    assert result is not None

    assert result.startswith("[READ-FUSE: LOG/DATA PROFILE -- NOT FULL FILE]")
    assert "Why: Large log/data file read without StartLine/EndLine" in result
    assert f"Lines: {len(lines)}" in result

    # Timeline anchors
    assert "--- TIMELINE ANCHORS (line=time) ---" in result
    assert "L1=10:00:00" in result

    # Template profile: >15 distinct templates -> shows 15 (top 12 + 3 rare >=2 hits)
    tmpl_section = result.split("--- MESSAGE TEMPLATES & FIELD SAMPLES", 1)[1].split("--- ERROR / WARN INDEX", 1)[0]
    assert f"25 distinct; showing {rf.LOG_MAX_TEMPLATES})" in tmpl_section
    assert "svc.worker00:" in tmpl_section
    assert "cache.layer:" in tmpl_section
    assert "db.pool:" in tmpl_section
    assert "svc.rare00:" in tmpl_section

    # Error/Warn/Traceback index: exact counts and exact line numbers (capped to last 12)
    fatal_line = next(i + 1 for i, l in enumerate(lines) if "FATAL runtime:" in l)
    tb_line = next(i + 1 for i, l in enumerate(lines) if "Traceback (most recent call last):" in l)
    assert f"--- ERROR / WARN INDEX (full file: ERROR=7, TRACEBACK=2, WARN=6; showing last {rf.LOG_MAX_ERROR_HITS}) ---" in result
    assert f"L{tb_line}:" in result
    assert f"L{fatal_line}:" in result

    # Head & Tail previews
    assert f"--- HEAD (L1-L{rf.LOG_HEAD_LINES}) ---" in result
    tail_start = len(lines) - rf.LOG_TAIL_LINES + 1
    assert f"--- TAIL (L{tail_start}-L{len(lines)}) ---" in result

    # Next steps guidance
    assert "Next steps:" in result
    assert 'rg -n "<pattern>"' in result
    assert f"<={rf.LOG_SLICE_MAX_LINES} lines" in result


def test_track_a_jsonl_and_ndjson_structured_templates(tmp_path: Path) -> None:
    # Direct verification of JSON template key format
    sample_tagged = json.dumps({"type": "request", "level": "info", "latency": 42, "path": "/api"})
    assert rf._line_template_key(sample_tagged, is_jsonl=True) == (
        "JSON[type=request, level=info] keys=(latency,level,path,type)"
    )
    sample_plain = json.dumps({"foo": 1, "bar": 2})
    assert rf._line_template_key(sample_plain, is_jsonl=True) == "JSON keys=(bar,foo)"

    # End-to-end profile on >20 KB .jsonl and .ndjson
    records: List[str] = []
    for i in range(220):
        records.append(json.dumps({"type": "http", "level": "info", "req_id": i, "msg": "x" * 60}))
    for i in range(60):
        records.append(json.dumps({"type": "job", "level": "warn", "job_id": i, "msg": "WARNING slow " + "y" * 50}))

    for ext in (".jsonl", ".ndjson"):
        p = _write_lf(tmp_path / f"events{ext}", records)
        assert p.stat().st_size > rf.LOG_DATA_MAX_BYTES
        res = rf.evaluate_file(str(p))
        assert res is not None
        assert res.startswith("[READ-FUSE: LOG/DATA PROFILE -- NOT FULL FILE]")
        assert "full file: 2 distinct; showing 2" in res
        assert "220x (L1    )" in res
        assert "60x (L221  )" in res


@pytest.mark.parametrize(
    ("ext", "delim", "label"),
    [(".csv", ",", "CSV"), (".tsv", "\t", "TSV")],
)
def test_track_a_tabular_csv_tsv_profile(tmp_path: Path, ext: str, delim: str, label: str) -> None:
    header = delim.join(["ts", "level", "service", "latency_ms", "message"])
    rows = [header] + [
        delim.join([f"2026-04-01 10:00:{i % 60:02d}", "ERROR", "api", str(i), "payload_" + "x" * 45])
        for i in range(400)
    ]
    p = _write_lf(tmp_path / f"metrics{ext}", rows)
    assert p.stat().st_size > rf.LOG_DATA_MAX_BYTES

    res = rf.evaluate_file(str(p))
    assert res is not None
    assert res.startswith("[READ-FUSE: LOG/DATA PROFILE -- NOT FULL FILE]")
    assert f"Tabular summary: ~5 columns ({label})" in res
    assert "--- TIMELINE ANCHORS" not in res
    assert "--- MESSAGE TEMPLATES" not in res
    assert "--- ERROR / WARN INDEX" not in res
    assert "--- HEAD (L1-L10) ---" in res
    assert "--- TAIL (" in res


def test_track_a_wide_slice_fires_and_targeted_or_small_slices_pass_through(tmp_path: Path) -> None:
    # First 300 lines are tiny ("ok\n" = 3 bytes -> 900 B <= 20 KB), next 600 lines are wide (~80 B each -> >48 KB)
    lines = ["ok"] * 300 + [f"2026-04-01 11:00:{i % 60:02d} INFO worker: item={i} data={'d' * 50}" for i in range(600)]
    p = _write_lf(tmp_path / "mixed.log", lines)
    assert p.stat().st_size > rf.LOG_DATA_MAX_BYTES

    # Wide log slice (>250 lines AND slice bytes > 20 KB) fires with Wide log/data slice
    wide_res = rf.evaluate_file(str(p), start_line=1, end_line=800)
    assert wide_res is not None
    assert "Why: Wide log/data slice (L1-L800, 800 lines > 250-line slice cap)" in wide_res

    # Wide line range (>250 lines) whose actual slice bytes <= 20 KB passes through
    tiny_wide_res = rf.evaluate_file(str(p), start_line=1, end_line=300)
    assert tiny_wide_res is None

    # Targeted slice <= 250 lines (exact boundary 250 lines) passes through even on bulky region
    assert rf.evaluate_file(str(p), start_line=350, end_line=599) is None  # 250 lines
    assert rf.evaluate_file(str(p), start_line=1, end_line=250) is None

    # 251 lines over bulky region (>20 KB) fires
    res_251 = rf.evaluate_file(str(p), start_line=350, end_line=600)
    assert res_251 is not None
    assert "Wide log/data slice (L350-L600, 251 lines > 250-line slice cap)" in res_251

    # Targeted slice via offset + limit (<= 250) extracted by _extract_args passes through
    fp, s, e, bo = rf._extract_args(
        {"toolCall": {"args": {"file_path": str(p), "offset": 350, "limit": 250}}}
    )
    assert (s, e, bo) == (350, 599, None)
    assert rf.evaluate_file(fp, start_line=s, end_line=e, byte_offset=bo) is None

    # ByteOffset-only read passes through
    assert rf.evaluate_file(str(p), byte_offset=4096) is None

    # Inverted range (StartLine > EndLine) passes through
    assert rf.evaluate_file(str(p), start_line=600, end_line=400) is None

    # StartLine beyond EOF passes through
    assert rf.evaluate_file(str(p), start_line=5000, end_line=6000) is None


# ---------------------------------------------------------------------------
# 2. Track A — Bulky Data (40 KB threshold)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filename",
    [
        "payload.json",
        "notes.txt",
        "package-lock.json",
        "uv.lock",
        "app.min.js",
        "styles.min.css",
        "bundle.js.map",
    ],
)
def test_track_a_bulky_data_threshold(tmp_path: Path, filename: str) -> None:
    mid_dir = tmp_path / "mid"
    mid_dir.mkdir()
    over_dir = tmp_path / "over"
    over_dir.mkdir()

    # 30 KB (between 20 KB and 40 KB) and exact 40 KB pass through
    mid_file = _write_exact_bytes(mid_dir / filename, 30 * 1024, line_prefix="entry ")
    assert rf.evaluate_file(str(mid_file)) is None

    exact_dir = tmp_path / "exact"
    exact_dir.mkdir()
    exact_file = _write_exact_bytes(exact_dir / filename, rf.BULKY_DATA_MAX_BYTES, line_prefix="entry ")
    assert rf.evaluate_file(str(exact_file)) is None

    # 45 KB (> 40 KB) fires log/data profile
    over_file = _write_exact_bytes(over_dir / filename, 45 * 1024, line_prefix="entry ")
    res = rf.evaluate_file(str(over_file))
    assert res is not None
    assert res.startswith("[READ-FUSE: LOG/DATA PROFILE -- NOT FULL FILE]")


# ---------------------------------------------------------------------------
# 3. Track A — Giant file (> FULL_SCAN_CAP_BYTES) partial head/tail seek
# ---------------------------------------------------------------------------


def test_track_a_giant_file_partial_head_tail_seek(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rf, "FULL_SCAN_CAP_BYTES", 64 * 1024)

    lines = [
        f"2026-04-01 12:00:{i % 60:02d} INFO stream.worker: seq={i} payload={'m' * 60}"
        for i in range(1300)
    ]
    lines.append("2026-04-01 12:59:58 WARN stream.worker: near end warning spike")
    lines.append("2026-04-01 12:59:59 ERROR stream.worker: fatal tail error marker")
    giant = _write_lf(tmp_path / "giant.log", lines)
    size = giant.stat().st_size
    assert 100 * 1024 < size < 200 * 1024  # ~120 KB on disk, never 10+ MB

    read_lines, total_lines, partial_scan = rf._read_text_lines_bounded(giant, size)
    assert partial_scan is True
    assert total_lines == -1
    assert "<<__TAIL_SPLIT__>>" in read_lines

    res = rf.evaluate_file(str(giant))
    assert res is not None
    assert res.startswith("[READ-FUSE: LOG/DATA PROFILE -- NOT FULL FILE]")
    assert "unknown (> 64.0 KB; head/tail sampled)" in res
    assert "(tail 256KB:" in res
    assert "ERROR=1, WARN=1" in res
    assert "TAIL: 2026-04-01 12:59:59 ERROR stream.worker: fatal tail error marker" in res
    assert f"--- HEAD (L1-L{rf.LOG_HEAD_LINES}) ---" in res
    assert f"--- TAIL (last {rf.LOG_TAIL_LINES} lines) ---" in res


# ---------------------------------------------------------------------------
# 4. Track B — Regular Source Code & Docs (<= 800 lines and <= 44 KB)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ext", [".py", ".ts", ".md", ".rs", ".go"])
def test_track_b_regular_source_and_docs_pass_through(tmp_path: Path, ext: str) -> None:
    # Exactly at the 800-line ceiling and comfortably under 44 KB
    p = _write_lf(tmp_path / f"module{ext}", [f"// line {i}" for i in range(1, rf.SOURCE_MAX_LINES + 1)])
    assert p.stat().st_size <= rf.SOURCE_MAX_BYTES
    assert rf.evaluate_file(str(p)) is None


# ---------------------------------------------------------------------------
# 5. Track C — Monolith Source / Giant Docs (> 800 lines or > 44 KB)
# ---------------------------------------------------------------------------


def test_track_c_python_monolith_ast_outline(tmp_path: Path) -> None:
    lines: List[str] = [
        '"""Sample monolith module."""',
        "",
        "class Engine:",
        "    def start(self, host, port):",
        "        return (host, port)",
        "",
        "    async def fetch(self, url, *args, timeout=5, **kwargs):",
        "        return url",
        "",
        "def very_long_sig(alpha_param_one, beta_param_two, gamma_param_three, delta_param_four, epsilon_five):",
        "    return alpha_param_one",
        "",
        "async def top_async(item):",
        "    return item",
        "",
    ]
    # Pad past 800 lines
    for i in range(810):
        lines.append(f"# filler line {i}")

    py_file = _write_lf(tmp_path / "monolith.py", lines)
    res = rf.evaluate_file(str(py_file))
    assert res is not None
    assert res.startswith("[READ-FUSE: STRUCTURAL OUTLINE -- NOT VERBATIM SOURCE]")
    assert f"--- TOP PREVIEW (L1-L{rf.SOURCE_TOP_LINES}) ---" in res
    assert "--- OUTLINE (5 symbols/sections) ---" in res

    # Exact line ranges & methods/async defs
    assert "L3-L8          class Engine" in res
    assert "  L4-L5          def start(self, host, port)" in res
    assert "  L7-L8          async def fetch(self, url, *args, timeout, **kwargs)" in res
    assert "L13-L14        async def top_async(item)" in res

    # Long arg signature truncated to <= 70 chars with '...' in OUTLINE section
    outline_section = res.split("--- OUTLINE", 1)[1]
    sig_line = next(l for l in outline_section.splitlines() if "def very_long_sig(" in l)
    inside = sig_line.split("def very_long_sig(", 1)[1].rsplit(")", 1)[0]
    assert inside.endswith("...")
    assert len(inside) <= 70


def test_track_c_python_syntax_error_falls_back_to_regex(tmp_path: Path) -> None:
    lines = [
        "class BrokenClass:",
        "    def broken_fn(self, x:):",  # invalid syntax
        "        return x",
        "async def recover_me(val):",
        "    return val",
    ] + [f"# pad {i}" for i in range(810)]
    p = _write_lf(tmp_path / "broken.py", lines)

    res = rf.evaluate_file(str(p))
    assert res is not None
    assert res.startswith("[READ-FUSE: STRUCTURAL OUTLINE -- NOT VERBATIM SOURCE]")
    outline_section = res.split("--- OUTLINE", 1)[1]
    assert f"L{1:<13} class BrokenClass:" in outline_section
    assert f"L{2:<13} def broken_fn(self, x:):" in outline_section
    assert f"L{4:<13} async def recover_me(val):" in outline_section


def test_track_c_markdown_heading_tree_ignores_code_fences(tmp_path: Path) -> None:
    lines = [
        "# Title One",
        "intro line",
        "```bash",
        "# fake bash comment heading",
        "## fake inner heading",
        "```",
        "## Section Two",
        "~~~markdown",
        "### fake tilde fence heading",
        "~~~",
        "### Subsection Three",
    ] + [f"paragraph line {i}" for i in range(810)]
    p = _write_lf(tmp_path / "guide.md", lines)

    res = rf.evaluate_file(str(p))
    assert res is not None
    assert res.startswith("[READ-FUSE: STRUCTURAL OUTLINE -- NOT VERBATIM SOURCE]")
    outline_section = res.split("--- OUTLINE", 1)[1]
    assert "(3 symbols/sections)" in outline_section
    assert f"{'L1-L6':<14} # Title One" in outline_section
    assert f"{'L7-L10':<14} ## Section Two" in outline_section
    assert f"{f'L11-L{len(lines)}':<14} ### Subsection Three" in outline_section
    assert "fake bash comment heading" not in outline_section
    assert "fake tilde fence heading" not in outline_section


@pytest.mark.parametrize(
    ("filename", "header_lines", "expected_snippets"),
    [
        (
            "app.ts",
            [
                "export interface Config { port: number }",
                "export class Service {",
                "  run() {}",
                "}",
                "export async function startServer(cfg: Config) {}",
                "export const helper = (x: number) => x + 1;",
            ],
            ["export interface Config", "export class Service", "export async function startServer", "export const helper ="],
        ),
        (
            "lib.rs",
            [
                "pub struct Runner { id: u32 }",
                "pub enum Mode { Fast, Safe }",
                "impl Runner {",
                "    pub async fn execute(&self) {}",
                "}",
            ],
            ["pub struct Runner", "pub enum Mode", "impl Runner", "pub async fn execute"],
        ),
        (
            "main.go",
            [
                "package main",
                "type Server struct { Port int }",
                "func (s *Server) Start() error { return nil }",
                "func helper(x int) int { return x }",
            ],
            ["type Server struct", "func (s *Server) Start()", "func helper(x int)"],
        ),
        (
            "Widget.java",
            [
                "public class Widget {",
                "    public static int compute(int a) {",
                "        return a;",
                "    }",
                "}",
            ],
            ["public class Widget", "public static int compute(int a)"],
        ),
        (
            "engine.cpp",
            [
                "namespace core {",
                "struct Frame { int id; };",
                "class Engine {};",
                "}",
            ],
            ["namespace core", "struct Frame", "class Engine"],
        ),
    ],
)
def test_track_c_non_python_monoliths_regex_outline(
    tmp_path: Path, filename: str, header_lines: List[str], expected_snippets: List[str]
) -> None:
    lines = header_lines + [f"// filler {i}" for i in range(810)]
    p = _write_lf(tmp_path / filename, lines)
    res = rf.evaluate_file(str(p))
    assert res is not None
    assert res.startswith("[READ-FUSE: STRUCTURAL OUTLINE -- NOT VERBATIM SOURCE]")
    assert "--- OUTLINE (" in res
    for snippet in expected_snippets:
        assert snippet in res


def test_track_c_no_symbols_under_byte_cap_passes_through(tmp_path: Path) -> None:
    lines = [f"k{i}=v{i}" for i in range(900)]
    for ext in (".ini", ".cfg"):
        p = _write_lf(tmp_path / f"settings{ext}", lines)
        assert p.stat().st_size <= rf.SOURCE_MAX_BYTES
        assert rf.evaluate_file(str(p)) is None


def test_track_c_no_symbols_over_byte_cap_falls_back_to_top_and_tail(tmp_path: Path) -> None:
    lines = [f"key_{i:04d}: {'v' * 55}" for i in range(800)]
    for ext in (".yaml", ".sql"):
        p = _write_lf(tmp_path / f"dump{ext}", lines)
        assert p.stat().st_size > rf.SOURCE_MAX_BYTES
        res = rf.evaluate_file(str(p))
        assert res is not None
        assert res.startswith("[READ-FUSE: STRUCTURAL OUTLINE -- NOT VERBATIM SOURCE]")
        assert "--- OUTLINE (" not in res
        assert f"--- TOP PREVIEW (L1-L{rf.SOURCE_TOP_LINES}) ---" in res
        assert f"--- TAIL PREVIEW (L{len(lines) - 19}-L{len(lines)}) ---" in res


def test_track_c_monolith_with_any_explicit_range_passes_through(tmp_path: Path) -> None:
    lines = [f"def fn_{i}(): return {i}" for i in range(900)]
    p = _write_lf(tmp_path / "big.py", lines)
    assert rf.evaluate_file(str(p)) is not None

    assert rf.evaluate_file(str(p), start_line=1, end_line=800) is None
    assert rf.evaluate_file(str(p), start_line=10) is None
    assert rf.evaluate_file(str(p), end_line=50) is None
    assert rf.evaluate_file(str(p), byte_offset=1024) is None

    # offset + limit via _extract_args
    fp, s, e, bo = rf._extract_args({"toolCall": {"args": {"Path": str(p), "offset": 1, "limit": 900}}})
    assert rf.evaluate_file(fp, start_line=s, end_line=e, byte_offset=bo) is None


def test_track_c_outline_truncation_over_max_items(tmp_path: Path) -> None:
    total_funcs = rf.MAX_OUTLINE_ITEMS + 15
    lines: List[str] = []
    for i in range(total_funcs):
        lines.extend([f"def fn_{i:03d}():", f"    return {i}", "", "", "", "", ""])
    assert len(lines) > rf.SOURCE_MAX_LINES
    p = _write_lf(tmp_path / "many_funcs.py", lines)

    res = rf.evaluate_file(str(p))
    assert res is not None
    assert f"--- OUTLINE ({total_funcs} symbols/sections) ---" in res
    assert "... (+15 more; use `rg -n` to locate specific symbols)" in res


# ---------------------------------------------------------------------------
# 6. Hard Pass-Through & Malformed / Exceptional Input Handling + CLI E2E
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("ext", [".png", ".mp4", ".pdf", ".sqlite3", ".exe"])
def test_binary_extensions_pass_through(tmp_path: Path, ext: str) -> None:
    p = tmp_path / f"blob{ext}"
    p.write_bytes(b"A" * (60 * 1024))
    assert rf.evaluate_file(str(p)) is None


@pytest.mark.parametrize("ext", [".log", ".py"])
def test_nul_bytes_disguised_as_text_pass_through(tmp_path: Path, ext: str) -> None:
    p = tmp_path / f"disguised{ext}"
    p.write_bytes(b"header\x00binary" + b"x" * (60 * 1024))
    assert rf.evaluate_file(str(p)) is None


def test_utf16_bom_text_is_not_rejected_as_binary(tmp_path: Path) -> None:
    assert rf._is_binary_sample(b"\xff\xfeH\x00i\x00") is False
    assert rf._is_binary_sample(b"\xfe\xff\x00H\x00i") is False

    content = "\n".join(f"2026-04-01 09:00:{i % 60:02d} INFO utf16 line {i} {'a' * 30}" for i in range(300))
    p = tmp_path / "utf16.log"
    p.write_bytes(b"\xff\xfe" + content.encode("utf-16-le"))
    assert p.stat().st_size > rf.LOG_DATA_MAX_BYTES

    res = rf.evaluate_file(str(p))
    assert res is not None
    assert res.startswith("[READ-FUSE: LOG/DATA PROFILE -- NOT FULL FILE]")


def test_missing_and_directory_paths_pass_through(tmp_path: Path) -> None:
    assert rf.evaluate_file(str(tmp_path / "does_not_exist.log")) is None
    assert rf.evaluate_file(str(tmp_path)) is None


def test_extract_args_invalid_range_types_safely_ignored(tmp_path: Path) -> None:
    sample_path = str(tmp_path / "a.log")
    for bad in (True, False, -5, 0, "abc", None, "", [1], {"a": 1}):
        fp, s, e, bo = rf._extract_args(
            {"toolCall": {"args": {"Path": sample_path, "StartLine": bad, "EndLine": bad, "ByteOffset": bad}}}
        )
        assert fp == sample_path
        assert (s, e, bo) == (None, None, None)


def _run_main_in_process(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: List[str],
    stdin_text: str = "",
) -> str:
    monkeypatch.setattr(sys, "argv", ["read_fuse.py", *argv])
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin_text))
    rf.main()
    return capsys.readouterr().out.strip()


def test_cli_agy_hook_end_to_end_subprocess(tmp_path: Path) -> None:
    big_log = _build_rich_log(tmp_path / "app.log")
    small_py = _write_lf(tmp_path / "small.py", ["def ok():", "    return 1"])

    # 1. Firing payload returns {"overwriteResult": "..."}
    fired = _run_hook({"toolCall": {"args": {"Path": str(big_log)}}})
    assert "overwriteResult" in fired
    assert fired["overwriteResult"].startswith("[READ-FUSE: LOG/DATA PROFILE -- NOT FULL FILE]")

    # 2. Pass-through payload returns {}
    assert _run_hook({"toolCall": {"args": {"Path": str(small_py)}}}) == {}

    # 3. Errored tool call returns {} even on oversized file
    assert _run_hook({"error": "boom", "toolCall": {"args": {"Path": str(big_log)}}}) == {}

    # 4. Relative Path resolved against cwd
    rel_fired = _run_hook({"cwd": str(tmp_path), "toolCall": {"args": {"Path": "app.log"}}})
    assert "overwriteResult" in rel_fired

    # 5. Alternative arg keys: file_path + start_line/end_line + offset/limit
    alt_targeted = _run_hook(
        {"toolCall": {"args": {"file_path": str(big_log), "start_line": 1, "end_line": 100}}}
    )
    assert alt_targeted == {}

    alt_offset_wide = _run_hook(
        {"toolCall": {"args": {"file_path": str(big_log), "offset": 1, "limit": 400}}}
    )
    assert "overwriteResult" in alt_offset_wide
    assert "Wide log/data slice" in alt_offset_wide["overwriteResult"]

    # 6. Malformed JSON & empty stdin safely print {} and exit 0 via subprocess
    assert _run_hook("{not valid json") == {}
    assert _run_hook("") == {}


@pytest.mark.parametrize(
    "raw_stdin",
    [
        "{not valid json",
        "",
        "[1, 2, 3]",
        '"just a string"',
        "{}",
        json.dumps({"toolCall": "not-a-dict"}),
        json.dumps({"toolCall": {"args": ["not", "a", "dict"]}}),
    ],
)
def test_main_malformed_and_edge_payloads_return_empty_object(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], raw_stdin: str
) -> None:
    out = _run_main_in_process(monkeypatch, capsys, ["--harness", "agy"], stdin_text=raw_stdin)
    assert json.loads(out) == {}


def test_main_bad_start_line_and_alt_offset_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    small_py = _write_lf(tmp_path / "ok.py", ["x = 1"])
    big_log = _build_rich_log(tmp_path / "alt.log")

    for bad in (True, False, -5, 0, "not-an-int"):
        out = _run_main_in_process(
            monkeypatch,
            capsys,
            ["--harness", "agy"],
            stdin_text=json.dumps({"toolCall": {"args": {"Path": str(small_py), "StartLine": bad}}}),
        )
        assert json.loads(out) == {}

    # Targeted offset + limit passes through cleanly
    out_targeted = _run_main_in_process(
        monkeypatch,
        capsys,
        ["--harness", "agy"],
        stdin_text=json.dumps({"toolCall": {"args": {"file_path": str(big_log), "offset": 10, "limit": 100}}}),
    )
    assert json.loads(out_targeted) == {}


def test_cli_inspect_mode(tmp_path: Path) -> None:
    small_py = _write_lf(tmp_path / "tiny.py", ["x = 1"])
    big_log = _build_rich_log(tmp_path / "inspect.log")

    p_pass = _run_cli(["--inspect", str(small_py)])
    assert p_pass.stdout.strip() == "PASS-THROUGH"

    p_fire = _run_cli(["--inspect", str(big_log)])
    assert p_fire.stdout.startswith("[READ-FUSE: LOG/DATA PROFILE -- NOT FULL FILE]")

    p_slice = _run_cli(["--inspect", str(big_log), "--start", "1", "--end", "50"])
    assert p_slice.stdout.strip() == "PASS-THROUGH"


# ---------------------------------------------------------------------------
# 7. auditors/audit_read_fuse.py
# ---------------------------------------------------------------------------


def test_audit_read_fuse_before_after_and_empty_dirs(tmp_path: Path) -> None:
    from datetime import datetime, timezone

    sys.path.insert(0, str(REPO_ROOT / "auditors"))
    import audit_read_fuse as arf  # noqa: E402

    brain = tmp_path / "brain"
    # Before cutoff session: 2 reads, 1 46KB truncation
    b_log = brain / "11111111-1111-1111-1111-111111111111" / ".system_generated" / "logs" / "transcript.jsonl"
    b_log.parent.mkdir(parents=True)
    b_log.write_text(
        "\n".join(
            [
                json.dumps({"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-15T10:00:00Z"}),
                json.dumps(
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "tool_calls": [
                            {"name": "read_file", "args": {"Path": "a.log"}},
                            {"name": "read_file", "args": {"Path": "b.py", "StartLine": 1, "EndLine": 50}},
                        ],
                    }
                ),
                json.dumps({"step_index": 2, "type": "GENERIC", "content": "output truncated at the 46080-byte limit"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # After cutoff session: 3 reads (1 Track A log profile, 1 Track C outline, 1 reading read_fuse.py itself ignored)
    a_log = brain / "22222222-2222-2222-2222-222222222222" / ".system_generated" / "logs" / "transcript.jsonl"
    a_log.parent.mkdir(parents=True)
    a_log.write_text(
        "\n".join(
            [
                json.dumps({"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-17T10:00:00Z"}),
                json.dumps(
                    {
                        "step_index": 1,
                        "type": "PLANNER_RESPONSE",
                        "tool_calls": [
                            {"name": "read_file", "args": {"Path": "app.log"}},
                            {"name": "read_file", "args": {"Path": "huge.py"}},
                            {"name": "read_file", "args": {"Path": "read_fuse.py", "StartLine": 1, "EndLine": 100}},
                        ],
                    }
                ),
                json.dumps(
                    {
                        "step_index": 2,
                        "type": "GENERIC",
                        "content": "[READ-FUSE: LOG/DATA PROFILE -- NOT FULL FILE]\nPath: /tmp/app.log\nSize: 100.0 KB | Lines: 1000\nprofile body",
                    }
                ),
                json.dumps(
                    {
                        "step_index": 3,
                        "type": "GENERIC",
                        "content": "[READ-FUSE: STRUCTURAL OUTLINE -- NOT VERBATIM SOURCE]\nPath: /tmp/huge.py\nSize: 50.0 KB | Lines: 1200\noutline body",
                    }
                ),
                json.dumps(
                    {
                        "step_index": 4,
                        "type": "GENERIC",
                        "content": "Showing lines 1-100 of 787\n[READ-FUSE: LOG/DATA PROFILE -- NOT FULL FILE]\nPath: x\nSize: 10 KB",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    # Empty brain directory (missing transcript resilience)
    (brain / "empty-dir-no-logs").mkdir(parents=True)

    res = arf.analyze_read_fuse(brain, datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc))
    assert res["skipped_missing_transcript"] == 1
    assert res["before"]["sessions"] == 1
    assert res["before"]["trunc_46k"] == 1
    assert res["before"]["fuse_triggers_total"] == 0
    assert res["after"]["sessions"] == 1
    assert res["after"]["total_reads"] == 3
    assert res["after"]["fuse_triggers_total"] == 2
    assert res["after"]["by_track"] == {"track_a_log_profile": 1, "track_c_monolith_outline": 1}
    assert res["after"]["by_extension"] == {".log": 1, ".py": 1}
    assert res["after"]["bytes_accounting"]["original_bytes_total"] == 150 * 1024
    assert res["after"]["bytes_accounting"]["size_reduction_pct"] > 95.0
