# Experiment 001: Single-Turn 247K Context Explosion Autopsy & 224-Session Baseline Audit

> **Backing Evidence (English-only)** · Synthesized in [Topic 001 Final Report](../REPORT.md)

- **Date**: 2026-12-15
- **Harness / Model**: Antigravity App `v2.41.1` / `gemini-4-neon-xhigh` (512K platform ceiling)
- **Environment**: Windows 11 · Windows PowerShell 5.1 (UTF-8 CP 65001)
- **Target Session**: `session-001a` (`sample-desktop-app` screen-recording debug: `debug-recording.mp4`)
- **Status**: `Validated (Diagnosis Complete)`

---

## 1. Trigger & Initial Misdiagnosis

During a single troubleshooting prompt (`分析问题：debug-recording.mp4`), the Antigravity context meter jumped to **`247.4K / 512K` (48%)** by Step 43 and finished the turn at **`316.4K / 512K` (62%)** by Step 80.

Initial intuition blamed the 3m51s video file. Extracting exact per-turn API usage (`input_tokens + cache_read_tokens + output_tokens`) from `transcript_full.jsonl` and fitting a character-feature regression across pure-text turns proved the exact opposite.

---

## 2. Exact Token Attribution for `session-001a`

### At Screenshot Moment (Step 43: `247,069` input + `319` output = `247.4K`)

| Source | Est. Tokens | Share | Details |
| :--- | ---: | ---: | :--- |
| **1. Raw full-file reads of two runtime logs** | **~108.7K** | **44.0%** | `core.log` (155KB / 963 lines) read in 4 full chunks (~73.1K) + `llama-server.log` (111KB / 1,066 lines) in 2 chunks (~35.6K) |
| **2. Parallel whole-file reads of 12 source files** | **~74.4K** | **30.1%** | `backend.rs` (710L), `commit_gate.py` (666L), `native_controller.ts` (501L), etc. (~211KB total) |
| **3. System instructions, tool schemas & memory** | ~31.8K | 12.9% | System prompt + tool declarations + L0/L3 hooks + `media-inspection` skill + `.memory/*` |
| **4. 720p proxy video (231.3s)** | ~26.4K | **10.7%** | `debug-recording_720p.mp4` (4.9MB) ≈ **114 tok/s** |
| **5. Model thinking & tool-call outputs** | ~5.9K | 2.4% | First 7 planner turns `output_tokens` |

### At Final Completion (Step 80: `316.4K`)
- Runtime logs: ~110.3K (34.9%)
- Whole-file reads of 21 source files: ~109.7K (34.7%, reading 9 more files including `main.py`, `scanner.ts`, `sherpa_onnx.py`, `config.py`)
- System instructions + hooks + skills + memory: ~35.6K (11.2%)
- Video + 6 targeted 1080p crops (~1.06K/image): ~32.7K (10.3%)
- Model thinking & final report output: ~28.2K (8.9%)

### Three Structural Findings
1. **Gemini Single-Digit Tokenizer Penalty**: The two logs totaled 226,657 chars containing **44,986 digits** (timestamps, millisecond latencies, JSON coordinates). Gemini's SentencePiece tokenizer splits every digit into 1 token, inflating logs to `~1.9 chars/token` (nearly 1.5× denser than source code's `~2.78 chars/token`). At Step 65, a PowerShell aggregation script extracted all `llama-server.log` errors and token jumps in just **1.6K tokens**.
2. **Harness Truncation Prompt Actively Encourages Full Swallows**: `read_file` allows up to 800 lines / 46,080 bytes per call, and on overflow prints: `To read the rest of this line range, call this tool again with the same StartLine and EndLine and ByteOffset=46080`—directly inviting 3 parallel `ByteOffset` reads to consume the rest of `core.log`.
3. **Attribution Split (~70% Harness × ~30% Model)**:
   - Across 223 local sessions, even `claude-opus-5-5-high` running inside AGY dropped to **1.6%** line-range slicing across 125 `read_file` calls—confirming AGY lacks Claude Code's `Read` token cap, dedicated `GrepTool`, and hot-cache `Microcompact (cache_edits)`.
   - On the model side, Gemini 4 Neon's 1M window + 95%-discounted Prompt Cache ($0.15/1M) reduces post-training pressure on per-task token austerity: on Terminal-Bench 4.1, Neon costs 37.5% of GPT-6.3 Astra per token ($3/$15 vs. $8/$40), yet ends up 32% more expensive per task ($5.82 vs. $4.40). Within AGY, `neon-xhigh` fired ≥3 parallel `read_file` calls on 8.0% of turns (max 10) vs. 3.1% on `neon-medium`.

---

## 3. Machine-Wide 224-Session Pre-Probe Baseline (`../data/baseline_2026-12-15.json`)

| Metric | Pre-Probe Baseline (224 Sessions) | Root Cause |
| :--- | :--- | :--- |
| Total commands / non-zero rate | `3,865` cmds / **12.0%** (463 non-zero) | Environment friction accounted for 37.6% of all failures |
| PS 5.1 quoting / parser failures | **140 errors** | `python -c "..."` escaped quotes stripped by PowerShell 5.1 |
| MSYS2 Python PATH shadowing | **26 missing-module + 8 SSL fails** | `<MSYS2_PYTHON>` shadowed `<FULL_PYTHON>` |
| Fast CLIs vs. PS fallbacks | **`rg = 0`, `jq = 1`** vs. `Select-String = 198`, `Get-ChildItem = 512` | `rg 15.1` & `jq` were installed on PATH and worked natively in PS 5.1, but generic tool prompts deterred usage |
| `read_file` slicing / 46KB truncs | `4,441` reads / **25.2%** sliced / **57** truncs | No native grep guidance + whole-file reading habit |
| Context peaks & subagent isolation | P50 `71.9K` · P90 `342.6K` · ≥300K **34 (15.2%)** · Compacts **37** | Built-in read-only `research` subagent invoked only **1 time** |
| Anti-inertia guard metric | **18.1 tools / user-turn** | Baseline for detecting whether future tweaks cause extra steps |

---

## 4. Verdict & Strategic Filtering

- **Rejected `Orchestrator`**: Cross-model handoffs break KV Prefix Cache reuse and add coordination latency.
- **Rejected heavy third-party MCPs (`context-mode`, global `Serena` / `CodeGraph`) & `Caveman Mode`**: High maintenance and persistent schema tax against a 32.8K baseline, or false economy on cheap output prose.
- **Next Step (`EXP-002`)**: Deploy **Minimal Tier A**—a zero-rule, zero-blocking `SessionStart` dynamic capability probe—to measure how much friction vanishes purely from unblinding the model before adding any hard guards.
