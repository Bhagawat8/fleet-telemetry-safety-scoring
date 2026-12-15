Bhagawat Karhale

# SafeSKOR — Vehicle Safety Scoring, Data Quality, and Production Handoff

Use SafeSKOR V0 to prioritise fleet operations vehicle reviews. Hold scores when coverage or telemetry health is weak. Keep insurer pricing and driver scoring disabled until independent outcome validation and verified driver-shift attribution pass governance gates.

---

## Part A — Pre-Screen Written Questions

### 1. What must Aurik add before scoring when a vendor sends `alert_id`, `time`, `alert_type`, `plate_number`, `latitude/longitude`, `alert_validity`, and `images/video_url`?
Resolve canonical `tenant_id`, `fleet_id`, `vendor_id`, `vehicle_id`, and `device_id` using the vehicle assignment active at `event_time`, rather than trusting raw `plate_number` across tenants. Retain the original `alert_id`, source timezone, normalized UTC timestamps (`event_time_utc`, `ingested_at_utc`, `processed_at_utc`), source revision, and `mapping_version` for idempotent replay. Add mapped `canonical_event_type`, `risk_pillar`, `severity_tier`, `trust_weight`, and an explicit media-presence flag. Join window exposure (`km` or proxy), installed sensor/pillar support, and nullable verified driver-shift attribution where available.

### 2. Why is raw alert count a poor scoring input? Give an example for overspeed and fatigue.
Raw counts ignore exposure, severity, duration, vendor firing cadence, and false positives, making high-mileage safe trucks look worse than low-mileage reckless ones. Eight alerts over `400 km` represent 20 times the risk rate of eight alerts over `8,000 km`, while chattering firmware can split one incident into twenty consecutive messages. For overspeed, twenty brief `2 km/h` edge bursts on a highway corridor carry far less crash risk than two sustained `+35 km/h` breaches in an urban zone. For fatigue, repeated low-quality DMS camera triggers caused by sunglasses or glare are hardware noise compared with a confirmed microsleep event during night driving.

### 3. If `driver_name` and `driver_phone_number` are null in alerts, should we publish driver SafeSKOR?
No. Commercial trucks frequently rotate drivers across shifts, so publishing a driver score from missing or stale metadata blames the wrong person or creates un-auditable profiles. Aurik should score the alert strictly at the `vehicle_id` and `fleet_id` level, mark the event unattributed, and set `driver_score_eligible = false`. Driver-level scoring should unlock only after verified shift binding (RFID swipe, mobile sign-in, or audited dispatch roster) reaches high coverage and V0 validation completes.

### 4. 50% of messages in a scoring window are in DLQ due to throttling. The scorer produced a value. What should happen?
Hold the score from external release, flag `publication_status = HOLD`, set `data_confidence = LOW` (capped `<= 0.50`), and keep `insurer_ready = false`. Half-missing windows introduce severe selection bias because dropped messages often coincide with peak traffic or alert spikes, making blind periods appear falsely safe. Operations should see only an incomplete-coverage diagnostic warning while engineering resolves the throttling bottleneck. Once the dead-letter queue drains, replay events by `event_time_utc` and recompute an updated `score_snapshot` after verifying completeness recovery.

### 5. Why keep `event_time`, `ingested_at`, `processed_at`, and `scored_at` separately?
Each timestamp isolates a different system boundary that collapses if combined. `event_time` assigns driving behavior to the true historical window when the event occurred, even for late buffered uploads. `ingested_at` measures edge-to-cloud transmission lag, while `processed_at` tracks internal ETL normalization, human validity updates, and DLQ replay delays. `scored_at` records point-in-time snapshot lineage for customer disputes and prevents lookahead data leakage during future ML model training.

### 6. What should be authoritative in SafeSKOR V1: deterministic score or ML prediction?
The deterministic score must be authoritative in V1. At launch, Aurik lacks multi-vendor, exposure-normalized insurance claim labels across fleets to validate a supervised ML model safely. Deterministic pillar formulas provide clear reason codes, predictable monotonic behavior, and defensible audit trails that fleet operators can inspect and challenge. Predictive ML should run strictly in shadow mode in parallel until forward outcome validation proves calibration and lift.

### 7. How would you validate a future claim-risk model?
Freeze features strictly at `scored_at` and observe verified insurance claims over a fixed forward horizon (such as `6` months after allowing for claim-reporting lag). Evaluate out-of-time temporal holdouts combined with fleet-grouped (`GroupKFold`) splits so unseen fleets and later periods are tested without leakage. Measure discrimination via AUC/Gini and top-decile claim lift, alongside calibration via Brier score, reliability curves, and observed-to-expected (`O/E`) ratios stratified by vehicle class, vendor, and mileage band. Require calibrated uplift over a simple exposure-normalized baseline before promoting ML from shadow mode.

### 8. Is device uptime a behavioral risk score input?
No. Device uptime measures hardware and cellular observability, not driver skill or vehicle behavior. Low uptime does not make a vehicle safe—silent offline gaps merely hide risk—nor does poor modem connectivity prove tampering or reckless driving by itself. Uptime belongs strictly inside `data_confidence` and release gates so low-uptime vehicles are placed on `HOLD` rather than receiving artificially high safety scores.

### 9. Vendor introduces a new `alert_type`. What should the pipeline do?
Never crash ingestion, drop the message, or guess a risk penalty into live scores. Store the raw payload immutably in the archive, classify the unseen string as `UNKNOWN_UNMAPPED` (`scoring_included = false`), trigger an automated schema-drift alert to data engineering, and flag the vehicle's window coverage gap (`UNMAPPED_VENDOR_ALERTS_PRESENT`, blocking `insurer_ready`). Once engineering and data science approve a versioned mapping rule with unit tests, replay affected historical windows cleanly under the new `mapping_version`.

### 10. What should the score API return beyond `score=78`?
Return full entity, window, and lineage metadata (`vehicle_id`, `window_start`, `window_end`, `scored_at`, `snapshot_id`, `score_version`, `mapping_version`, `feature_version`). Include behavioral decomposition (`pillars` risk penalties, event counts, and top `reason_codes` with estimated point impact) so operators see exactly why points were deducted. Crucially, separate driving risk from governance by exposing `exposure_km`, `exposure_tier`, `supported_pillars`, `data_confidence` (`0–1` and band), `score_maturity`, `publication_status` (`OPS_ONLY`/`HOLD`), `consent_active`, `driver_score_eligible`, `insurer_ready`, and `ineligibility_reasons[]`.

---

## Part B — Design Case

### 1. Data Audit & Assumptions

> **Workspace Data Note:** Aurik's SafeSKOR PDF brief references sample JSON payloads (`alert` and `vehicle/device status`), though no external JSON sample files were supplied alongside the PDF. Rather than fabricate external claims, this audit evaluates every schema field and failure mode named in the brief (`alert_id`, `time`, `alert_type`, `plate_number`, `latitude/longitude`, `alert_validity`, `images/video_url`, `driver_name`, `driver_phone_number`, plus vehicle/device telemetry status) and pairs them with two runnable JSON test suites built to that exact schema:
> 1. **`track2_safeskor/synthetic_sample_payloads.json`** (6 vehicles, 12 alerts — end-to-end fleet showcase)
> 2. **`track2_safeskor/messy_vendor_edge_payload.json`** (3 vehicles, 6 alerts — messy multi-vendor stress fixture testing `+05:30` IST timestamps, inconsistent plate formatting, 60 s burst floods, out-of-order `FALSE_POSITIVE` overrides, `0.0 km` parked truck preservation, `CAMERA_OBSTRUCTED`, and unknown alert quarantine)

| Audit Area | What the Data Supports Today | Gaps & Real-World Risks | V0 Engineering Mitigation |
| :--- | :--- | :--- | :--- |
| **Driver attribution** | Vehicle matching via `vehicle_id` or normalized `plate_number`. | `driver_name` and `driver_phone_number` are nullable (missing in 9/12 demo alerts), unstandardized, and unsafe across multi-driver shift rotations. | Score strictly at **vehicle level** in V0 (`driver_score_eligible = false` across all V0 outputs) until verified shift binding exists. |
| **Exposure gaps** | Windowed CAN odometer, GNSS distance, active hours, or active days when supplied. | Missing CAN odometers or intermittent pings leave small/zero denominators that explode raw alert rates (`VEH-03`: 65 km GNSS, `VEH-04`: hours proxy only). | 4-tier **exposure proxy hierarchy** preserving genuine `0.0 km` parked vehicles + `200 km` Bayesian smoothing prior (`E_eff = km/100 + 2`). |
| **Media coverage** | Visual confirmation (`images_url`, `video_url`, `images/video_url`) on camera-equipped triggers (9/12 demo alerts). | Bandwidth throttling or GPS-only trackers omit media (`VEH-03` unreviewed w/o media); unreviewed triggers carry false-positive noise. | Weight trust by verification (`1.0` confirmed, `0.70` unreviewed w/ media, `0.45` w/o media, `0.25` disputed, `0.0` false positive). |
| **Device & feature support** | Explicit `supported_pillars` per vehicle across Speed, Dynamics, Attention, and Proximity. | GPS-only vehicles (`VEH-04`, 2/4 pillars) emit zero DMS/ADAS alerts; treating absent cameras as zero risk rewards blind hardware. | Re-normalize weights across supported pillars only, cap confidence (`<= 0.74` partial, `<= 0.50` empty), and block `insurer_ready`. |
| **Stale, offline & DLQ states** | `device_uptime_pct`, `dlq_drop_pct`, `is_stale_offline`, and `OPS_*` faults (`CAMERA_OBSTRUCTED`, `DEVICE_OFFLINE`). | Offline modems, `50%` DLQ throttling (`VEH-05`), stale status (`VEH-04`), or missing health telemetry look falsely clean without explicit holds. | Force `publication_status = HOLD` (`<= 0.50 LOW`) on stale, missing/invalid health, `>=20%` DLQ, `<60%` uptime, or tamper alerts. |

---

### 2. Canonical Event Mapping

Raw payloads pass through `mapping_version = canon-map-v0.4.0` before scoring. Every alert requires explicit `vendor_id`, `alert_id`, `Z` or UTC offset timestamp (e.g., `+05:30`), and unique `vehicle_id` or `plate_number` within one tenant; invalid identifiers, naive timestamps, or unrecognized `severity` strings fail closed (`ValueError`) to stop corrupt batches.

| Vendor `alert_type` | `canonical_event_type` | Risk Pillar | Base Weight | Default Severity |
| :--- | :--- | :--- | :---: | :--- |
| `OVERSPEED` | `SPEED_OVERSPEED` | `SPEEDING_COMPLIANCE` | `1.0` | `MEDIUM` |
| `EXCESSIVE_SPEEDING` | `SPEED_EXCESSIVE` | `SPEEDING_COMPLIANCE` | `2.2` | `HIGH` |
| `SPEEDING_SCHOOL_ZONE` | `SPEED_ZONE_VIOLATION` | `SPEEDING_COMPLIANCE` | `2.5` | `HIGH` |
| `HARSH_BRAKE` | `DYNAMICS_HARSH_BRAKE` | `HARSH_VEHICLE_DYNAMICS` | `1.5` | `MEDIUM` |
| `HARSH_ACCEL` | `DYNAMICS_HARSH_ACCEL` | `HARSH_VEHICLE_DYNAMICS` | `1.1` | `LOW` |
| `HARSH_CORNER` | `DYNAMICS_HARSH_CORNER` | `HARSH_VEHICLE_DYNAMICS` | `1.4` | `MEDIUM` |
| `FATIGUE` / `DROWSINESS` | `ATTENTION_FATIGUE` | `DRIVER_ATTENTION_STATE` | `2.4` | `HIGH` |
| `MICROSLEEP` | `ATTENTION_MICROSLEEP` | `DRIVER_ATTENTION_STATE` | `4.0` | `CRITICAL` |
| `DISTRACTION` | `ATTENTION_DISTRACTION` | `DRIVER_ATTENTION_STATE` | `1.8` | `MEDIUM` |
| `PHONE_USE` | `ATTENTION_PHONE_USE` | `DRIVER_ATTENTION_STATE` | `2.2` | `HIGH` |
| `NO_SEATBELT` | `ATTENTION_SEATBELT` | `DRIVER_ATTENTION_STATE` | `1.6` | `MEDIUM` |
| `FCW` | `ADAS_FORWARD_COLLISION_WARN` | `ADAS_COLLISION_PROXIMITY` | `3.0` | `HIGH` |
| `TAILGATING` | `ADAS_HEADWAY_VIOLATION` | `ADAS_COLLISION_PROXIMITY` | `1.7` | `MEDIUM` |
| `LDW` | `ADAS_LANE_DEPARTURE` | `ADAS_COLLISION_PROXIMITY` | `1.2` | `LOW` |
| `COLLISION_IMPACT` | `ADAS_COLLISION_IMPACT` | `ADAS_COLLISION_PROXIMITY` | `5.0` | `CRITICAL` |

- **Operational & tamper isolation (`OPERATIONAL_HEALTH`, `scoring_included = false`):**
  - Major faults (`DEVICE_OFFLINE`, `CAMERA_OBSTRUCTED`, `TAMPER_POSSIBLE`) deduct `0.25` each (up to `0.35`) from confidence, cap confidence `<= 0.50 (LOW)`, trigger `HOLD`, and block `insurer_ready` (`CAMERA_OBSTRUCTED_OR_DEVICE_FAULT`).
  - Minor warnings (`LOW_VOLTAGE`, `HEARTBEAT_MISSED`) deduct `0.05` each (up to `0.10`) without altering driving behavior.
- **Validity, revisions & burst clustering:** Keep only the latest revision (`updated_at` / `processed_at` / `ingested_at`) per `(vendor_id, alert_id)` before window assignment. Then cluster matching `canonical_event_type` alerts on the same vehicle within `60 s` of cluster start (`BURST_COOLDOWN_S = 60.0`), retaining the highest-contribution incident and recording `burst_suppressed_count`.
- **Unknown-event quarantine:** Unseen `alert_type` values map to `UNKNOWN_UNMAPPED` (`scoring_included = false`), archive raw payloads immutably, trigger schema-drift alerts, penalize confidence (`<= 0.74`, or `<= 0.50` when `>= 50%` unknown), and block `insurer_ready`.

---

### 3. Deterministic V0 Scoring Design

SafeSKOR V0 computes a bounded `[0, 100]` score where **`100.0` = cleanest driving** and lower values indicate greater observed risk:

#### Step 1 — Incident Contribution ($c_i$)
   $$c_i = w_{\text{base}}(e_i) \times m_{\text{sev}}(s_i) \times m_{\text{ctx}}(x_i) \times m_{\text{trust}}(v_i, \text{media}_i) \times 2^{-\text{age\_days}_i / 14}$$
   - **Severity ($m_{\text{sev}}$):** `LOW = 0.6`, `MEDIUM = 1.0`, `HIGH = 1.6`, `CRITICAL = 2.5` (validated strictly against allowed tiers).
   - **Context ($m_{\text{ctx}}$):** Defaults to `1.0`; multiplies by `1 + min(0.60, excess_kmh × 0.015)`, `1 + min(0.40, max(0, duration_s - 5) × 0.02)`, and `1.15` for `is_night = true`.
   - **Recency:** 14-day exponential half-life measured relative to `window_end`.

#### Step 2 — Exposure Proxy Hierarchy & Smoothing
   - **Priority 1 (`1.00` quality):** `can_odometer_km` (preserves legitimate `0.0 km` parked readings without falling back).
   - **Priority 2 (`0.85` quality):** `gnss_distance_km` (preserves `0.0 km`).
   - **Priority 3 (`0.60` quality):** `active_driving_hours × 35 km/h`.
   - **Priority 4 (`0.35` quality):** `active_days × 120 km/day` (capped at `PROVISIONAL` maturity and `LOW` confidence).
   - **Priority 5 (`0.00` quality):** No usable exposure (`TIER0_NO_EXPOSURE`).
   - **Effective exposure:** $E_{\text{eff}} = (\text{exposure\_km} / 100) + 2.0$ (`200 km` Bayesian prior prevents short-trip variance explosions).

#### Step 3 — Pillar Saturation & Composite SafeSKOR
   - Pillar rate: $R_p = \frac{\sum_{i \in p} c_i}{E_{\text{eff}}}$, bounded risk penalty: $P_p = 100 \cdot (1 - \exp(-\alpha_p R_p))$ with provisional $\alpha_p \in \{1.25, 1.25, 1.45, 1.55\}$ across Speed, Dynamics, Attention, and Proximity.
   - Equal base weights (`0.25`) are normalized across `supported_pillars` only; $\text{SafeSKOR} = \text{round}(\text{clip}(100 - \sum_{p \in \text{supported}} \tilde{w}_p P_p,\; 0,\; 100), 1)$.
   - **Worked example (`VEH-02`, `3,100 km`, $E_{\text{eff}} = 33.0$):** Attention contributes `9.902` (`P = 35.28`), Speed `5.898` (`20.02`), Dynamics `1.452` (`5.35`), Proximity `6.983` (`27.96`) -> mean penalty `22.15` -> **`SafeSKOR = 77.8`**, with `ATTENTION_MICROSLEEP` contributing `8.82` deducted points.

---

### 4. Confidence, Maturity, and Insurer-Readiness Separation

| Governance Output | Values / Formula | Purpose & Hard Gates |
| :--- | :--- | :--- |
| **`data_confidence` & `publication_status`** | `0.30*(1-dlq) + 0.25*uptime + 0.20*exposure_quality + 0.15*pillar_share + 0.10*min(1 - 2*unknown_ratio, evidence_share)` minus fault penalties. `LOW < 0.55` (`HOLD`), `MEDIUM < 0.80` (`OPS_ONLY`), `HIGH >= 0.80` (`OPS_ONLY`). | Capped `<= 0.50 (LOW)` for invalid/missing health, `>=20%` DLQ, `<60%` uptime, stale status, zero/day-only exposure, no supported pillar, major fault (`CAMERA_OBSTRUCTED`), or `>=50%` unknown alerts. Capped `<= 0.74 (MEDIUM)` for partial pillars, any unknown alert, `<50%` evidence on behavioral events, or hours-based exposure. |
| **`score_maturity`** | `NASCENT`, `PROVISIONAL`, `MATURE` | `MATURE`: measured distance (`TIER1` or `TIER2`) with `>= 1,500 km` and `>= 20` active days; `PROVISIONAL`: `>= 300 km` and `>= 5` days (non-zero tier); otherwise `NASCENT`. |
| **`insurer_ready` & DPDP Consent** | Boolean + `ineligibility_reasons[]` | Requires **all** of: `consent_active = true`, `MATURE`, `HIGH` confidence, `dlq <= 5%`, `100%` pillar support, `0` unmapped alerts, `0` major faults, not stale, measured distance, AND a validated model version (`V0` always appends `SCORE_VERSION_NOT_VALIDATED`). |

**Why the two paradoxes require separate outputs:**
- **High risk (low SafeSKOR) that is NOT insurer-ready (`VEH-03`):** Scores **`59.4`** over just `65 km` (`2` active days) from unreviewed alerts without media (`COLLISION_IMPACT`, `EXCESSIVE_SPEEDING`). Ops reviews the incident immediately (`OPS_ONLY`), yet `MATURITY_NASCENT`, `CONFIDENCE_MEDIUM`, and `SCORE_VERSION_NOT_VALIDATED` prevent underwriting an annual policy from `65 km`.
- **High SafeSKOR (low apparent risk) that is LOW-confidence (`VEH-04`, `VEH-05`, `VEH-06`):** `VEH-04` (`98.4`, `32%` uptime, 2/4 pillars, stale), `VEH-05` (`98.4`, `50%` DLQ backlog), and `VEH-06` (`100.0`, `100%` unknown alerts) look clean on SafeSKOR alone—yet all three are pinned to `0.50 (LOW)` and forced to `HOLD` so sensor blindness never masquerades as safe driving.

---

### 5. Python Demo, Multi-Vendor Stress Test & Sensitivity

#### Demo 1 — 6-Vehicle Fleet Showcase (`synthetic_sample_payloads.json`)
```powershell
.\.venv\Scripts\python.exe track2_safeskor\safeskor_engine.py
```
```text
=== SAFESKOR V0 FLEET SCORING DEMO ===
vehicle_id  safeskor  exposure_km            exposure_tier    confidence    maturity   status  insurer_ready  driver_eligible               top_reason                                                                                                                                                                 gates_blocked
    VEH-01      99.2       4200.0       TIER1_CAN_ODOMETER    1.0 (HIGH)      MATURE OPS_ONLY          False            False  DYNAMICS_HARSH_BRAKE(1)                                                                                                                                                   SCORE_VERSION_NOT_VALIDATED
    VEH-02      77.8       3100.0       TIER1_CAN_ODOMETER   0.99 (HIGH)      MATURE OPS_ONLY          False            False  ATTENTION_MICROSLEEP(1)                                                                                                                                                   SCORE_VERSION_NOT_VALIDATED
    VEH-03      59.4         65.0      TIER2_GNSS_DISTANCE 0.74 (MEDIUM)     NASCENT OPS_ONLY          False            False ADAS_COLLISION_IMPACT(1)                                                                                                                MATURITY_NASCENT,CONFIDENCE_MEDIUM,SCORE_VERSION_NOT_VALIDATED
    VEH-04      98.4        630.0 TIER3_ACTIVE_HOURS_PROXY     0.5 (LOW) PROVISIONAL     HOLD          False            False  DYNAMICS_HARSH_ACCEL(1) MATURITY_PROVISIONAL,CONFIDENCE_LOW,DLQ_INCOMPLETE_WINDOW,INCOMPLETE_SAFETY_PILLAR_COVERAGE,DEVICE_STALE_OR_OFFLINE,NO_MEASURED_DISTANCE_EXPOSURE,SCORE_VERSION_NOT_VALIDATED
    VEH-05      98.4       2400.0       TIER1_CAN_ODOMETER     0.5 (LOW)      MATURE     HOLD          False            False DYNAMICS_HARSH_CORNER(1)                                                                                                              CONFIDENCE_LOW,DLQ_INCOMPLETE_WINDOW,SCORE_VERSION_NOT_VALIDATED
    VEH-06     100.0       1900.0       TIER1_CAN_ODOMETER     0.5 (LOW)      MATURE     HOLD          False            False                     NONE                                                                                                     CONFIDENCE_LOW,UNMAPPED_VENDOR_ALERTS_PRESENT,SCORE_VERSION_NOT_VALIDATED
```

#### Demo 2 — Messy Multi-Vendor Stress Run (`messy_vendor_edge_payload.json`)
```powershell
.\.venv\Scripts\python.exe track2_safeskor\safeskor_engine.py track2_safeskor\messy_vendor_edge_payload.json
```
```text
=== SAFESKOR V0 FLEET SCORING DEMO ===
vehicle_id  safeskor  exposure_km      exposure_tier  confidence maturity   status  insurer_ready  driver_eligible              top_reason                                                                                               gates_blocked
     MV-01      97.4       2200.0 TIER1_CAN_ODOMETER 0.99 (HIGH)   MATURE OPS_ONLY          False            False DYNAMICS_HARSH_BRAKE(1)                                                                                 SCORE_VERSION_NOT_VALIDATED
     MV-02     100.0          0.0 TIER1_CAN_ODOMETER   0.5 (LOW)  NASCENT     HOLD          False            False                    NONE                                                 MATURITY_NASCENT,CONFIDENCE_LOW,SCORE_VERSION_NOT_VALIDATED
     MV-03     100.0       2600.0 TIER1_CAN_ODOMETER   0.5 (LOW)   MATURE     HOLD          False            False                    NONE CONFIDENCE_LOW,UNMAPPED_VENDOR_ALERTS_PRESENT,CAMERA_OBSTRUCTED_OR_DEVICE_FAULT,SCORE_VERSION_NOT_VALIDATED
```

- **Alpha sensitivity check (`80%` / `100%` / `120%`):** Holding events fixed, `VEH-02` shifts `81.7 -> 77.8 -> 74.2` and `VEH-03` shifts `62.5 -> 59.4 -> 57.2`, proving arbitrary thresholds like `80` should not trigger automated actions until validated on loss outcomes.
- **Automated test suite (`22 passed` in `test_safeskor.py`):** Verifies 6-vehicle separation, validity revision precedence & 60 s bursts, parked `0.0 km` preservation, Tier-4 & tamper blocks, DPDP consent, replay permutation invariance, DLQ `19.99%` vs `20%` `HOLD` boundary, absent sensors, ambiguous plates, V0 driver-scoring lock, missing/invalid health `HOLD`, fail-closed alert/severity errors, and single-pass O(N) normalization.

---

### 6. Shadow ML Plan

- **Labels:** Verified insurance claims (`claim_occurred` in next 6 months, `claims / 100k km`, loss cost / vehicle-year) closed only after statutory claim-reporting lag.
- **Feature groups:** Exposure-normalized canonical event rates by pillar/severity, kinematic intensity/duration stats (`speed_excess_kmh`, night share), `30d` vs `90d` behavioral trend deltas, and missingness/device-class covariates (audited so sensor blindness is never learned as safety).
- **Validation:** Strict out-of-time temporal split nested with fleet-grouped CV (`GroupKFold` by `fleet_id`). Evaluate Brier score, reliability diagrams, AUC/Gini, and top-decile lift across vehicle classes, vendors, and mileage bands.
- **Leakage risks:** Post-crash retroactive `alert_validity` human edits (`updated_at > claim_date`), overlapping scoring/outcome windows (`scored_at` must precede label horizon), and plate/device swaps across trucks.
- **Calibration & promotion:** Start with exposure-offset logistic regression / GLM vs calibrated gradient-boosted trees; fit isotonic/Platt calibration on an earlier validation slice; promote from shadow mode **only** after beating baseline Brier + top-decile lift across two unseen cohorts with `O/E` within `0.9–1.1`, independent sign-off, PSI drift alerts, and instant rollback.

---

### 7. Backend & API Handoff

#### Core Persistence Schemas (Partitioned by `tenant_id`, UTC Everywhere)

| Table | Primary / Unique Keys | Stored Columns |
| :--- | :--- | :--- |
| **`canonical_event`** | `PK (tenant_id, vendor_id, alert_id)` | `fleet_id`, `vehicle_id`, `device_id`, `driver_id` (nullable), `assignment_evidence`, `event_time_utc`, `ingested_at_utc`, `processed_at_utc`, `source_timezone`, `revision`, `payload_hash`, `raw_payload_uri`, `raw_alert_type`, `canonical_event_type`, `pillar`, `severity_tier`, `alert_validity`, `has_media`, `trust_weight`, `scoring_included`, `exclusion_reason`, `mapping_version`. |
| **`feature_aggregate`** | `PK (tenant_id, vehicle_id, window_start_utc, window_end_utc, feature_version, input_revision)` | `exposure_km`, `exposure_tier`, `active_days`, `device_uptime_pct`, `dlq_drop_pct`, `is_stale_offline`, `supported_pillars[]`, `unmapped_alert_count`, `burst_suppressed_count`, `ops_health_alerts[]`, `pillar_contributions` (`JSONB`), `pillar_valid_counts` (`JSONB`), `pillar_rejected_fp_counts` (`JSONB`), `source_event_revisions[]`. |
| **`score_snapshot`** | `PK snapshot_id (UUID)` | `tenant_id`, `vehicle_id`, `window_start_utc`, `window_end_utc`, `scored_at_utc`, `score_version`, `mapping_version`, `feature_version`, `calibration_version`, `consent_active`, `safeskor`, `pillars` (`JSONB`), `reason_codes` (`JSONB`), `data_confidence`, `confidence_band`, `score_maturity`, `publication_status`, `insurer_ready`, `ineligibility_reasons[]`, `driver_score_eligible`, `shadow_ml_score`, `is_superseded`, `superseded_by_snapshot_id`. |

#### Operations Score API Response (`GET /v1/vehicles/VEH-02/safeskor`)

```json
{
  "snapshot_id": "9f8c2a1b-4410-4b88-9e21-0c5a18a4e321",
  "vehicle_id": "VEH-02",
  "window": {
    "start_utc": "2026-11-15T00:00:00Z",
    "end_utc": "2026-12-15T00:00:00Z",
    "scored_at_utc": "2026-12-15T00:05:12Z"
  },
  "versions": {
    "score_version": "safeskor-v0.4.0",
    "mapping_version": "canon-map-v0.4.0",
    "feature_version": "feat-v0.4.0"
  },
  "safeskor": 77.8,
  "publication_status": "OPS_ONLY",
  "pillars": {
    "SPEEDING_COMPLIANCE": {"supported": true, "event_count": 1, "rejected_false_positive_count": 0, "weighted_contribution": 5.898, "pillar_risk": 20.02},
    "HARSH_VEHICLE_DYNAMICS": {"supported": true, "event_count": 1, "rejected_false_positive_count": 0, "weighted_contribution": 1.452, "pillar_risk": 5.35},
    "DRIVER_ATTENTION_STATE": {"supported": true, "event_count": 1, "rejected_false_positive_count": 0, "weighted_contribution": 9.902, "pillar_risk": 35.28},
    "ADAS_COLLISION_PROXIMITY": {"supported": true, "event_count": 2, "rejected_false_positive_count": 0, "weighted_contribution": 6.983, "pillar_risk": 27.96}
  },
  "reason_codes": [
    {"event_type": "ATTENTION_MICROSLEEP", "count": 1, "contribution": 9.9, "point_impact": 8.82},
    {"event_type": "SPEED_EXCESSIVE", "count": 1, "contribution": 5.9, "point_impact": 5.0},
    {"event_type": "ADAS_FORWARD_COLLISION_WARN", "count": 1, "contribution": 5.0, "point_impact": 5.0}
  ],
  "exposure_km": 3100.0,
  "exposure_tier": "TIER1_CAN_ODOMETER",
  "data_confidence": 0.99,
  "confidence_band": "HIGH",
  "score_maturity": "MATURE",
  "consent_active": true,
  "driver_score_eligible": false,
  "insurer_ready": false,
  "ineligibility_reasons": ["SCORE_VERSION_NOT_VALIDATED"],
  "supported_pillars": ["ADAS_COLLISION_PROXIMITY", "DRIVER_ATTENTION_STATE", "HARSH_VEHICLE_DYNAMICS", "SPEEDING_COMPLIANCE"]
}
```

#### Versioning, Corrections & Replay Rules
- **Idempotency & tie-breaking:** Resolve `(vendor_id, alert_id)` using the latest `updated_at` / `processed_at` / `ingested_at` timestamp; the V0 demo breaks identical-timestamp ties deterministically by sorted JSON text, while production quarantines conflicting identical-timestamp revisions for review.
- **Event-time backfill:** When a correction moves an alert's timestamp or vehicle assignment, rebuild both old and new windows/vehicles atomically from `canonical_event`.
- **Append-only audit:** Never overwrite historical `score_snapshot` rows—publish a new `snapshot_id` tagged with current version strings and link `superseded_by_snapshot_id` so identical raw inputs always reproduce identical scores.
