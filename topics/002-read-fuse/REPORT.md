# Topic 002: Tiered Physical Read Fuse (`read-fuse`) — Cohort Analysis Report

**English** · [简体中文](REPORT.zh-CN.md) · [Topic Card](README.md) · [All Reports](../README.md) · [README](../../README.md)

> **Topic Scope**: Eliminating raw `.log`/`.jsonl` context bombs and blind mid-file source truncations via a file-type-aware `PostToolUse.overwriteResult` physical circuit breaker ([`modules/read-fuse/read_fuse.py`](../../modules/read-fuse/read_fuse.py)), while keeping regular source reading 100% pass-through.
>
> **Backing Evidence**: [`auditors/audit_read_fuse.py`](../../auditors/audit_read_fuse.py) · [`data/compare_2026-12-29.json`](data/compare_2026-12-29.json) · [`tests/test_read_fuse.py`](../../tests/test_read_fuse.py)
>
> **Status**: `Validated` (13-day `425`-session post-deploy cohort verified on `2026-12-29` against `235` pre-deploy sessions)

---

## 1. Executive Scorecard

Measured via `python auditors/audit_read_fuse.py --cutoff 2026-12-16T10:00:00Z` across `660` local AGY transcripts (`235` before vs. `425` after):

| Dimension | Before `read-fuse` (`235` Sessions) | After `read-fuse` (`425` Sessions) | Verdict |
| :--- | :---: | :---: | :--- |
| **Total `read_file` Calls** | `4,691` | `8,011` | Large real-world engineering sample |
| **Pass-Through Rate (Track B & Ranged)** | `100.00%` | **`98.58%`** (`7,897 / 8,011`) | Surgical non-interference on normal reads |
| **Genuine Fuse Triggers** | `0` | **`114`** across **`61`** sessions (`1.42%`) | `85` Track C outlines + `29` Track A log profiles |
| **46 KB Truncations / 1,000 Reads** | `13.86` (`65 / 4,691`) | **`9.49`** (`76 / 8,011`, **`-31.5%`**) | Significant drop in blind mid-file truncations |
| **Raw Payload Intercepted → Returned** | — | **`9.46 MB` → `371.8 KB`** (`114` measured) | **`-96.1%`** payload compression (`~2.27M` tok saved) |
| **Sliced Read Ratio (`StartLine`/`EndLine`)** | `24.9%` | `22.2%` (`-2.7 pp`) | Safe bare monolith inspection without pre-guessing |

**Bottom Line**: Across `8,011` post-deploy `read_file` calls, `read-fuse` stayed completely silent on **`98.58%`** of reads and intervened surgically on the **`1.42%`** (`114` calls) that would have blown up context—compressing **`9.46 MB`** of raw logs and monolith files into **`371.8 KB`** of actionable structural profiles and AST/heading outlines (**`-96.1%`** size reduction, saving **`~2.27M`** conservative tokens) while cutting `46 KB` truncation frequency per 1,000 reads by **`31.5%`**.

---

## 2. Trigger Breakdown by Track & Extension

From [`data/compare_2026-12-29.json`](data/compare_2026-12-29.json) (`114` verified triggers across `61` post-deploy sessions):

| Track | Triggers | Share | File Extensions Observed | What Replaced Raw Output |
| :--- | :---: | :---: | :--- | :--- |
| **Track C · Monolith Source / Giant Docs** (`> 800 lines` or `> 44 KB`, bare call) | **`85`** | `74.6%` | `.py` (`57`), `.tsx` (`10`), `.md` (`9`), `.ts` (`8`), `.css` (`1`) | Top 30 lines + Python AST / regex / Markdown `Lstart-Lend` outline |
| **Track A · Logs & Bulky Data** (`> 20 KB` logs / `> 40 KB` bulky, bare or `> 250`-line slice) | **`29`** | `25.4%` | `.txt` (`11`), `.json` (`8`), `.jsonl` (`7`), `.log` (`3`) | Timeline anchors, template frequency + schema samples, error/warn index, head/tail |
| **Track B · Regular Code & Targeted Slices** | **`0`** | `0.0%` | All normal code (`<= 800 lines` & `<= 44 KB`) and targeted slices | 100% pass-through (`{}`) |

---

## 3. Honest Caveats & Boundaries

1. **Why did `trunc_46k` drop by `31.5%` rather than to `0`?**
   `audit_read_fuse.py` counts all `"truncated at the 46080-byte limit"` events in `GENERIC` records, which include explicitly ranged `read_file` calls (e.g., `StartLine=1, EndLine=800` on dense minified/JSON lines that intentionally pass through Track C) as well as large `run_command` outputs. Track A/C specifically targets *unranged* monolith reads and *wide/unranged* log swallows without blocking explicit targeted inspection.
2. **Conservative Token Savings Estimate**:
   `~2,272,109` saved tokens uses a standard `4 bytes/token` estimate on `9,088,436` bytes saved. Because Gemini's SentencePiece tokenizer splits every digit in timestamped `.log` / `.jsonl` files into 1 token (~1.9 chars/token), actual token savings on Track A triggers are higher.
3. **Regression Safety**:
   Verified via [`tests/test_read_fuse.py`](../../tests/test_read_fuse.py) covering Track A thresholds (`20 KB` / `40 KB`), wide vs. targeted log slices (`250`-line boundary), giant `> 10 MB` head/tail seek, Track B pass-through, Track C Python AST / `SyntaxError` fallback / Markdown code-fence isolation / multi-language regex outlines, binary/NUL detection, UTF-16 BOM safety, and malformed stdin CLI payloads.

---

## 4. Reproducing This Audit

```powershell
python .\auditors\audit_read_fuse.py --cutoff 2026-12-16T10:00:00Z --save-json .\topics\002-read-fuse\data\compare_2026-12-29.json
```
