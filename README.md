# Aurik Data Scientist Assessment — Bhagawat Karhale

Complete solution for both tracks of the **Aurik Technologies** Data Scientist assessment, built for clarity, reproducibility, auditability, and production engineering handoff.

---

## 1. Project Overview

Aurik builds **SafeSKOR**, a vendor-neutral risk and evidence platform for commercial fleets that transforms raw, incomplete multi-vendor telematics and camera alerts into trustworthy vehicle safety decisions, audit trails, and future insurance underwriting workflows.

This repository delivers two complementary projects under one reproducible Python workspace:

1. **Track 1 — Telemetry Commissioning Exercise (`track1_telemetry/`)**
   - Audits a 5-minute bench run (`[2026-02-17 09:00:00 UTC, 2026-02-17 09:05:00 UTC)`) across two gateways from different manufacturers (`AX-0417` and `BL-0022`) sharing GNSS RF and cellular carrier links.
   - Verifies signal semantics (`gnss_speed`, `can_speed_kmh`, `fix/sats/hdop`, `rssi_dbm`), diagnoses speed and outage anomalies with record-level evidence, provides a general-purpose Python CLI (no hard-coded IDs/slots/answers), documents 6 automated edge-case tests, and evaluates driver-score pitfalls and India DPDP Act 2023 privacy rules.
2. **Track 2 — SafeSKOR Design & Scoring Engine (`track2_safeskor/`)**
   - Answers all 10 pre-screen architecture questions (`Part A`) and provides the full end-to-end SafeSKOR V0 design (`Part B`), including data audit, 16-type canonical mapping, deterministic exposure-normalized scoring, orthogonal governance gates (`data_confidence`, `score_maturity`, `DPDP consent`, `insurer_ready`), a Shadow ML validation plan, and backend/API data contracts.
   - Includes a working deterministic scoring engine (`safeskor_engine.py`), two JSON test suites (6-vehicle showcase + messy multi-vendor stress fixture), and 22 automated pytest checks.

---

## 2. Repository Structure & File Map

```text
Aurik_Assignment/
├── Project documents/                           # Unedited source materials from Aurik
│   ├── Telemetry-exercise-candidate-brief.docx  # Track 1 brief & rubric
│   ├── Aurik_DS_Assessment_Candidate_Brief (1).pdf  # Track 2 brief & rubric
│   └── bench_messages.csv                       # 35-row bench CSV (SHA-256 verified)
├── track1_telemetry/                            # Track 1 deliverables
│   ├── bhagawat_karhale_telemetry_exercise.md   # Complete report (Parts 1–4, sources, trace, outputs)
│   ├── bhagawat_karhale_telemetry_check.py      # Reusable CLI script (takes any CSV path)
│   ├── bhagawat_karhale_test_telemetry_check.py # 6 automated edge-case & boundary tests
│   └── bhagawat_karhale_synthetic_edge_cases.csv# Custom CSV fixture for Check 1
├── track2_safeskor/                             # Track 2 deliverables
│   ├── bhagawat_karhale_safeskor_memo.pdf       # Formatted 7-page executive PDF memo
│   ├── bhagawat_karhale_safeskor_memo.md        # Full Markdown source memo (Part A & Part B)
│   ├── safeskor_engine.py                       # SafeSKOR V0 deterministic engine & CLI
│   ├── test_safeskor.py                         # 22 automated tests (gates, replay, stress)
│   ├── synthetic_sample_payloads.json           # 6-vehicle demonstration fixture
│   └── messy_vendor_edge_payload.json           # 3-vehicle messy multi-vendor stress fixture
├── README.md                                    # Project overview, findings & runbook (this file)
├── requirements.txt                             # Pinned Python dependencies (pandas, pytest)
├── pytest.ini                                   # Pytest discovery rules for both tracks
└── .gitignore                                   # Excludes .venv/, caches, and local trash/
```

*(Note: `trash/` and `.venv/` are local workspace directories excluded via `.gitignore` and not part of the Git submission.)*

---

## 3. Track 1 — Telemetry Commissioning Summary

- **Dataset integrity:** `Project documents/bench_messages.csv` (35 rows incl. header) matches the mandatory SHA-256 checksum `793bbd70c2b4731894160775c1ee076106cfa1e888e8c2883df6a20018e6a303`.
- **Delivery & timeliness (`[09:00:00, 09:05:00) UTC`, on-time <= 30 s):**
  - **`AX-0417` (15 s POS cadence):** `20` expected slots -> `19` delivered (`95.0%`), `18` on time (`90.0%`), `1` duplicate resend (`R012` at `09:01:15`), `1` late buffered record (`R020`, `42 s`), `1` missing slot (`09:04:00`, `seq=10` absent despite `seq` advancing `9 -> 11`), `2` out-of-window rows excluded (`R001` before start, `R035` at exclusive end).
  - **`BL-0022` (30 s POS cadence, local `UTC+02:00`):** `10` expected slots -> `8` delivered (`80.0%`), `8` on time (`80.0%`), `2` missing slots (`09:02:30`, `09:03:00`), `1` out-of-window row excluded (`R034`), and `-1 s` latency on `R005/R017/R030` due to ~1–2 s device clock drift ahead of server NTP.
- **Key root-cause findings:**
  - **`R013` false zero (`BL-0022`, `09:01:30 UTC`):** Vehicle did **not** stop (`fix=V`, `sats=3`, `hdop=25.0`, undocumented `0.0 m/s` fallback); concurrent `AX-0417` `R014` on the same GNSS splitter reports `72.0 km/h` (`fix=1`, `can=75.60 km/h`).
  - **`R008` CAN fault (`AX-0417`, `09:00:45 UTC`):** `can_speed_kmh = 256.00` while `gnss_speed = 54.1 km/h` is raw J1939 `0xFFFF` (`65535 / 256 = 255.996 -> 256.00`, "Not Available") decoded without range validation (`0x0000–0xFAFF` = `0–250.996 km/h`).
  - **`R016` CAN vs GNSS gap (`75.60` vs `71.7 km/h`):** Systematic **~5.0% proportional wheel-speed over-read** across all `14` valid moving pairs (`median ratio = 1.050000`, `min = 1.038462`, `max = 1.055866`).
  - **`09:02:15–09:03:30 UTC` gap:** Simultaneous uplink interruption across both independent gateways with continuous `uptime_s` (no reboot) and valid GNSS/CAN inside `AX-0417` buffered flush (`R020–R022`, while its `09:02:30` HB was discarded and `BL-0022` dropped 2 POS slots).

---

## 4. Track 2 — SafeSKOR V0 Architecture & Summary

- **Note on source data:** Aurik did not supply separate external JSON sample files alongside the PDF brief. Accordingly, `synthetic_sample_payloads.json` (6 vehicles) and `messy_vendor_edge_payload.json` (3 vehicles) model the brief's exact schema and real-world edge cases transparently.
- **Core pipeline (`01 Match -> 02 Clean -> 03 Score -> 04 Release`):**
  1. **Match & normalize:** Enforce explicit UTC offsets, resolve vehicles by `vehicle_id` or normalized unique `plate_number` within a single tenant, map 16 vendor alert types across 4 pillars (`Speed`, `Dynamics`, `Attention`, `Proximity`), isolate operational/tamper types (`CAMERA_OBSTRUCTED`, `DEVICE_OFFLINE`, `TAMPER_POSSIBLE`), quarantine `UNKNOWN_UNMAPPED`, and fail closed on invalid IDs, timestamps, or unrecognized `severity` labels.
  2. **Clean & cluster:** Keep only the latest `alert_validity` revision per `(vendor_id, alert_id)` before windowing, then collapse same-type burst repeats within `60 s` to one peak incident (`burst_suppressed_count`).
  3. **Score (`SafeSKOR 0–100`):** Weight events by base severity, severity tier, context, media/validity trust, and 14-day half-life decay; normalize over a 4-tier exposure hierarchy (preserving genuine `0.0 km` parked vehicles) with a `200 km` Bayesian smoothing floor; saturate per-pillar penalties smoothly across supported sensors.
  4. **Govern & release:** Strictly separate driving risk (`SafeSKOR`) from `data_confidence` (`LOW / MEDIUM / HIGH`), `score_maturity` (`NASCENT / PROVISIONAL / MATURE`), DPDP `consent_active`, `driver_score_eligible` (always `false` in V0), and `insurer_ready` (`false` across all V0 outputs via `SCORE_VERSION_NOT_VALIDATED` until independent claim validation passes).
- **Demo results (`synthetic_sample_payloads.json`):**
  - `VEH-01` (`99.2`, `1.00 HIGH`, `MATURE`, `OPS_ONLY`), `VEH-02` (`77.8`, `0.99 HIGH`, `MATURE`, `OPS_ONLY` — severe confirmed nighttime microsleep/FCW/speeding), `VEH-03` (`59.4`, `0.74 MEDIUM`, `NASCENT`, `OPS_ONLY`), `VEH-04` (`98.4`, `0.50 LOW`, `PROVISIONAL`, `HOLD`), `VEH-05` (`98.4`, `0.50 LOW` due to `50%` DLQ, `MATURE`, `HOLD`), `VEH-06` (`100.0`, `0.50 LOW` due to unmapped alert, `MATURE`, `HOLD`).

---

## 5. Setup, Commands & Verification

Tested with **Python `3.14.4`**, **pandas `3.1.2`**, and **pytest `9.2.0`**.

### Windows PowerShell (from project root)
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Track 1: run telemetry check on supplied bench CSV (or pass any compatible CSV path)
.\.venv\Scripts\python.exe track1_telemetry\bhagawat_karhale_telemetry_check.py "Project documents\bench_messages.csv"

# Track 2: run SafeSKOR V0 6-vehicle demo and messy multi-vendor stress fixture
.\.venv\Scripts\python.exe track2_safeskor\safeskor_engine.py
.\.venv\Scripts\python.exe track2_safeskor\safeskor_engine.py track2_safeskor\messy_vendor_edge_payload.json

# Run full automated test suite across both tracks (28 tests)
.\.venv\Scripts\python.exe -m pytest -v
```

*(On macOS/Linux, create `.venv` with `python3 -m venv .venv` and substitute `.venv/bin/python` with forward slashes `/`.)*

### Verified Test Coverage (`28 / 28` Passing)
- **Track 1 (`6 tests`):** Synthetic multi-edge-case CSV, 30 s/31 s boundary + `UTC+02:00` midnight rollover + off-schedule/blank-quality exclusion, rounded CAN `251.00` ambiguity, 1 ms off-schedule precision, partial-window clock alignment, and duplicate `msg_id` rejection.
- **Track 2 (`22 tests`):** 6-vehicle separation, revision override & 60 s burst clustering, parked `0.0 km` preservation + Tier-4/camera-tamper/DPDP-consent gates, replay invariance, alpha sensitivity (`80%/100%/120%`) & `19.99%/20%` DLQ threshold, absent sensors & ambiguous plates, V0 driver-scoring lock, missing/invalid health `HOLD` parametrized checks, invalid alert/severity batch-stop checks, messy multi-vendor `+05:30` stress payload, and linear single-pass normalization check.

---

## 6. Confidentiality Notice

The source briefs inside `Project documents/` are confidential assessment materials (`Confidential, do not share`). Keep any Git repository hosting these files strictly **Private**.
