# Aurik Data Scientist assessment — Bhagawat Karhale

| Task | Start here | Main result |
| --- | --- | --- |
| 1 · Telemetry commissioning | [Report and raw output](track1_telemetry/bhagawat_karhale_telemetry_exercise.md) | AX delivered 19 of 20 slots. BL delivered 8 of 10. |
| 2 · SafeSKOR | [Eight-page design memo](track2_safeskor/bhagawat_karhale_safeskor_memo.pdf) · [Markdown and full API example](track2_safeskor/bhagawat_karhale_safeskor_memo.md) | The scorer separates driving risk from the quality of the evidence. |

## Run both tasks

Run these commands in PowerShell from the project root. Tested with Python 3.14.4 and the versions in [requirements.txt](requirements.txt).

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Task 1 · Five-minute bench run
.\.venv\Scripts\python.exe track1_telemetry\bhagawat_karhale_telemetry_check.py "Project documents\bench_messages.csv"

# Task 2 · Six-vehicle demo, then the three-vehicle stress test
.\.venv\Scripts\python.exe track2_safeskor\safeskor_engine.py
.\.venv\Scripts\python.exe track2_safeskor\safeskor_engine.py track2_safeskor\messy_vendor_edge_payload.json

# Both tasks · 46 tests
.\.venv\Scripts\python.exe -m pytest -q
```

On macOS or Linux, create the environment with `python3 -m venv .venv`, use `.venv/bin/python` and replace backslashes in paths with forward slashes.

## Task 1 · Check the bench run

The [telemetry script](track1_telemetry/bhagawat_karhale_telemetry_check.py) accepts a CSV path. It assigns records by event time from 09:00 UTC up to, but excluding, 09:05 UTC on 17 February 2026. A slot is on time when the earliest copy arrives within 30 seconds.

| Gateway | Delivered | On time | Missing | Late |
| --- | ---: | ---: | ---: | ---: |
| AX-0417 | 19/20 (95%) | 18/20 (90%) | 1 | 1 |
| BL-0022 | 8/10 (80%) | 8/10 (80%) | 2 | 0 |

Across 14 usable AX records, the median CAN-to-GNSS speed ratio was **1.05**. The bench data alone cannot establish which source is more accurate.

The [tests](track1_telemetry/bhagawat_karhale_test_telemetry_check.py) include a [synthetic CSV](track1_telemetry/bhagawat_karhale_synthetic_edge_cases.csv), timing boundaries, duplicates and empty inputs. An empty file produces 30 missing slots and a speed evidence table with headers.

## Task 2 · Interpret the scores

The [scorer](track2_safeskor/safeskor_engine.py) reads a JSON object with `window_start`, `window_end`, `vehicles` and `alerts`. Both examples are synthetic. Add `--json` to either command for complete snapshots, including pillar values, reason codes and version numbers.

- In the [six-vehicle demo](track2_safeskor/synthetic_sample_payloads.json), VEH-02 scores **77.8** with high confidence. Its confirmed microsleep warrants review. VEH-06 scores **100.0** but its only alert is unmapped, so the result is on hold.
- In the [14-day stress test](track2_safeskor/messy_vendor_edge_payload.json), MV-01 scores **97.4** after a correction and burst filtering. MV-02 is parked. MV-03 has a camera obstruction and an unmapped alert.

`OPS_ONLY` allows internal fleet review. `HOLD` blocks release until the evidence is checked. V0 never authorizes driver scoring or insurer use. Rejected alerts stay in the driving audit counts and cannot raise confidence. Conflicting records at the latest timestamp stop the batch for review. The [tests](track2_safeskor/test_safeskor.py) cover corrections, vehicle matching, exposure, sensor coverage and release rules.

## Original materials

[Telemetry brief](Project%20documents/Telemetry-exercise-candidate-brief.docx) · [Bench CSV](Project%20documents/bench_messages.csv) · [SafeSKOR brief](Project%20documents/Aurik_DS_Assessment_Candidate_Brief%20%281%29.pdf)

The bench CSV contains 35 data records plus a header. [.gitattributes](.gitattributes) preserves its original line endings so the SHA-256 checksum stays unchanged across checkouts. Keep the assessment materials private.
