Bhagawat Karhale

# SafeSKOR for fleet operations

**Use V0 to decide which vehicles need review.** In the six-vehicle example, VEH-02 scores 77.8 after a confirmed microsleep and four other incidents. VEH-06 scores 100.0 because its only alert is unmapped. Hold that result until the event is understood.

## Part A · Pre-screen questions

### 1. What must Aurik add to a vendor alert?

Resolve the tenant, fleet, vendor, vehicle and device using the assignment active at the event time. Keep the source alert ID, revision, time zone, original record and UTC timestamps. Add the canonical type, risk pillar, severity, validity, evidence flag, trust weight and mapping version. Join distance, device coverage and any verified driver assignment for the same period.

### 2. Why do raw counts mislead?

Eight alerts in 400 km give 20 times the rate of eight in 8,000 km. Twenty speed alerts might describe one long breach, so group repeats and check the excess speed and duration. For fatigue, distinguish repeated camera warnings from a verified microsleep and compare incidents per monitored driving hour when available.

### 3. Should we publish a score when driver details are missing?

No. Several drivers can use one truck in a day. Keep the score at vehicle level and mark attribution unknown. A future driver score would need verified shift records and a check that they cover the driving period.

### 4. What if half the messages are in the dead-letter queue?

Hold the score and show a coverage warning. High-volume periods may have lost more messages, so a quiet window can hide risk. Resolve the throttling, replay the queued events into their original windows and check completeness before replacing the result.

### 5. Why keep four timestamps?

Event time selects the driving window. Ingestion time helps measure delivery delay, subject to device clock drift. Processing time tracks queue delays and reviews. Scoring time records when Aurik made the decision so a reviewer can reconstruct the evidence available then.

### 6. Which score should lead in V1?

Keep the deterministic score in charge of operational decisions. A reviewer can trace each penalty back to an event and challenge errors. Run machine learning in parallel while collecting enough verified claim outcomes to test it.

---

# What the data can support

## Part A · Questions 7 to 10

### 7. How would you validate a future claim-risk model?

Freeze features at each scoring date and follow verified claims for six months. Test on later periods and on fleets excluded from training. Compare ranking and calibration with a baseline across vehicle classes, mileage bands and vendors.

### 8. Does uptime measure driving behaviour?

No. Low uptime can reflect a weak connection or a device fault. Reduce confidence and investigate the missing coverage without deducting driving points.

### 9. How should a new alert type enter the pipeline?

Keep the raw alert, mark it UNKNOWN_UNMAPPED and exclude it from driving penalties. Flag the gap in confidence and notify the mapping owner. After approval and testing, version the mapping and replay affected windows.

### 10. What should the API return alongside the score?

Return vehicle ID, window, scoring time, snapshot ID and versions. Show exposure, supported pillars, event counts and the largest point deductions. Include confidence, maturity, publication status and the reasons for restricting use.

## Part B · 1. Data audit

The brief describes the expected fields. The following results use synthetic data. The six-vehicle file contains 12 alerts. A second file tests corrections, time zones and device failures on three vehicles.

| Check | Observed in the main demo | Operational implication |
|---|---|---|
| Identity | All 12 alerts match a vehicle. Only 3 carry a driver field. | Verify the roster at event time. Keep individual scores disabled. |
| Evidence | 9 of 12 have media links. Seven are confirmed, four unreviewed and one rejected. | A link alone cannot establish usable footage. Track review status separately. |
| Exposure | Four vehicles use CAN distance, one uses GNSS and one uses active hours. | Check odometer resets and GNSS gaps. Mark proxy distance explicitly. |
| Sensors | VEH-04 has two of four pillars and 32% uptime. Its device is stale. | Missing cameras leave attention and proximity unobserved. Hold the result. |
| Delivery | Half of VEH-05’s messages are queued. | Reconcile counts and replay the backlog before operational use. |
| Mapping | VEH-06 has one unknown type. | Investigate the new vendor event. A clean-looking score can reflect missing coverage. |

---

# From vendor alerts to incidents

## Part B · 2. Canonical mapping

Process one tenant at a time. Require vendor and alert IDs and timestamps with explicit offsets. Resolve the vehicle by ID or a unique normalised plate. Reject a batch when the identifiers point to different vehicles, a match fails or a severity label is invalid.

| Vendor type | Canonical event | Pillar | Base | Severity |
|---|---|---|---|---|
| OVERSPEED | SPEED_OVERSPEED | Speed | 1.0 | Medium |
| EXCESSIVE_SPEEDING | SPEED_EXCESSIVE | Speed | 2.2 | High |
| SPEEDING_SCHOOL_ZONE | SPEED_ZONE_VIOLATION | Speed | 2.5 | High |
| HARSH_BRAKE | DYNAMICS_HARSH_BRAKE | Dynamics | 1.5 | Medium |
| HARSH_ACCEL | DYNAMICS_HARSH_ACCEL | Dynamics | 1.1 | Low |
| HARSH_CORNER | DYNAMICS_HARSH_CORNER | Dynamics | 1.4 | Medium |
| FATIGUE | ATTENTION_FATIGUE | Attention | 2.4 | High |
| DROWSINESS | ATTENTION_FATIGUE | Attention | 2.4 | High |
| MICROSLEEP | ATTENTION_MICROSLEEP | Attention | 4.0 | Critical |
| DISTRACTION | ATTENTION_DISTRACTION | Attention | 1.8 | Medium |
| PHONE_USE | ATTENTION_PHONE_USE | Attention | 2.2 | High |
| NO_SEATBELT | ATTENTION_SEATBELT | Attention | 1.6 | Medium |
| FCW | ADAS_FORWARD_COLLISION_WARN | Proximity | 3.0 | High |
| TAILGATING | ADAS_HEADWAY_VIOLATION | Proximity | 1.7 | Medium |
| LDW | ADAS_LANE_DEPARTURE | Proximity | 1.2 | Low |
| COLLISION_IMPACT | ADAS_COLLISION_IMPACT | Proximity | 5.0 | Critical |

### Why these weights?

An impact and a microsleep call for immediate review. A lane departure can be intentional. Base weights express this starting priority. Use the supplied severity when valid and the table default when absent. Check for double counting between the base and severity when labels become available.

### Validity and device health

Trust is 1.00 for confirmed, valid or verified events, 0.25 for disputes, and zero for false positives, rejected alerts and invalid sensors. For unreviewed events use 0.70 with media and 0.45 without it. A rejected camera fault clears its own hold. Other faults still apply.

### One contribution per incident

Keep the latest revision per (vendor_id, alert_id) before filtering by event time. For the same vehicle and canonical type, group accepted driving alerts up to 60 seconds from the first alert and retain the largest contribution. Keep an audit count of suppressed repeats. Test the interval against labelled incidents to detect over-merging.

---

# How a vehicle earns its score

## Part B · 3. Deterministic V0 design

A higher score means fewer observed penalties per unit of exposure. The settings are provisional. Operators should compare vehicles with similar sensor coverage.

### Step 1. Weight each incident

> Contribution = base × severity × context × trust × 2^(−age in days / 14)

Use 0.6 for low severity, 1.0 for medium, 1.6 for high and 2.5 for critical. Measure age at the end of the window. A 14-day half-life gives recent events more influence.

Start context at 1. Multiply by 1 plus 1.5% per km/h above the limit, capped at 1.60. Multiply by 1 plus 2% per second beyond five seconds, capped at 1.40. Night adds a factor of 1.15. Missing context stays neutral.

### Step 2. Choose exposure for the same window

| Priority | Source | Quality | Rule |
|---|---|---|---|
| 1 | CAN distance | 1.00 | Use the odometer change in km. Preserve a measured zero. |
| 2 | GNSS distance | 0.85 | Use when CAN distance is absent. Check for gaps. |
| 3 | Driving hours | 0.60 | Multiply by 35 km/h. Cap confidence at medium. |
| 4 | Active days | 0.35 | Multiply by 120 km/day. Hold the result. |
| 5 | Missing | 0.00 | Hold for exposure data. |

Reject negative or non-finite inputs. Count distinct active UTC dates in the window. Reject impossible date counts and driving hours beyond the elapsed time.

### Step 3. Combine supported pillars

> Rate = sum of incident contributions in the pillar / (km / 100 + 2)
> Pillar risk = 100 × (1 − exp(−alpha × rate))
> SafeSKOR = 100 − mean risk across supported pillars

The extra 200 km smooths short trips but can understate early risk. Equal weights give each supported pillar the same share. Alpha controls how quickly penalties rise. Use 1.25 for speed and dynamics, 1.45 for attention and 1.55 for proximity. Round the final score to one decimal.

### Worked example · VEH-02

At 3,100 km the denominator is 33. Alert A201 is a confirmed night-time microsleep. Its age is 3.021 days, so 4 × 2.5 × 1.15 × 1 × 2^(−3.021/14) gives 9.902. Attention risk is 35.28. Speed, dynamics and proximity add 20.02, 5.35 and 27.96. Subtracting the mean from 100 gives **77.8**. A201 accounts for 8.82 points.

---

# When to release a result

## Part B · 4. Confidence, maturity and eligibility

### Confidence measures the available evidence

Express each input as a fraction from 0 to 1. Delivery is one minus the queued share. In production, compare expected messages with receipts as well, since upstream losses can bypass the queue.

> Confidence = 0.30 × delivery + 0.25 × uptime + 0.20 × exposure quality
> + 0.15 × supported pillar share + 0.10 × evidence quality − fault penalties

Evidence quality is the smaller of the confirmed-or-media share and max(0, 1 − 2 × unknown share). Use 1 for the first share when no driving events qualify. After revisions and burst filtering, divide unknowns by all retained alerts. Exclude rejected alerts from both shares.

An offline device, camera obstruction or suspected tampering costs 0.25 each, up to 0.35. Low voltage and missed heartbeats cost 0.05 each, up to 0.10. These deductions affect confidence only. Apply the lowest relevant cap, clamp to 0–1 and round to two decimals.

| Confidence | Conditions | Action |
|---|---|---|
| Cap at 0.50 | Missing or invalid health, stale device, uptime below 60%, at least 20% queued, major fault, zero or day-only exposure, no supported pillars, at least half unknown or a sensor conflict. | Hold and investigate. A driving alert outside declared coverage also suppresses the numeric score. |
| Cap at 0.74 | Partial pillars, any unknown alert, evidence on fewer than half of accepted driving events or an hours proxy. | Show the specific limitation with the result. |
| Final band | Low below 0.55, medium from 0.55 to below 0.80, high from 0.80. | Low means HOLD. Medium and high permit operations review only. |

### Maturity measures observation volume

Mature requires at least 1,500 measured km and 20 active days. Provisional requires at least 300 km and five active days. All other windows are nascent. Test these thresholds against month-to-month score stability before wider use.

### Insurer and driver eligibility

Every V0 snapshot carries SCORE_VERSION_NOT_VALIDATED. Insurer use requires independent approval, active consent under the proposed policy, mature status, high confidence, measured distance, all four pillars, at most 5% queued and no stale device, major fault or unmapped alert. Recheck permissions at access time. V0 publishes vehicle results only.

---

# Two fleet review examples

## Part B · 5. Python demonstration

Run the engine from the project root with the environment in the README. Both examples use UTC event time, include the window start and exclude the end. All results below are internal diagnostics. Held values stay out of normal publication.

### Six vehicles · 15 November to 15 December 2026

`python track2_safeskor/safeskor_engine.py`

| Vehicle | Score | km | Confidence | Maturity | Decision |
|---|---|---|---|---|---|
| VEH-01 | 99.2 | 4,200 | 1.00 High | Mature | Review brake |
| VEH-02 | 77.8 | 3,100 | 0.99 High | Mature | Review microsleep |
| VEH-03 | 59.4 | 65 | 0.74 Medium | Nascent | Review impact |
| VEH-04 | 98.4 | 630 proxy | 0.50 Low | Provisional | Hold · device |
| VEH-05 | 98.4 | 2,400 | 0.50 Low | Mature | Hold · queue |
| VEH-06 | 100.0 | 1,900 | 0.50 Low | Mature | Hold · mapping |

**VEH-03 needs an incident review.** Its score of 59.4 reflects an unreviewed impact and excessive speeding over only 65 km and two days. That short history leaves insufficient evidence for annual pricing.

**VEH-04 needs a device check.** Its 98.4 score comes from just two supported pillars and 32% uptime. Missing observation could explain the small penalty. VEH-05 and VEH-06 show how delivery gaps and unmapped events create the same problem.

### Multi-vendor checks · 1 to 15 December 2026

`python track2_safeskor/safeskor_engine.py track2_safeskor/messy_vendor_edge_payload.json`

| Vehicle | Active days | Score | Maturity | Decision |
|---|---|---|---|---|
| MV-01 | 12 | 97.4 | Provisional | Review one brake |
| MV-02 | 0 | 100.0 | Nascent | Hold · parked |
| MV-03 | 14 | 100.0 | Provisional | Hold · camera and mapping |

The 14-day window limits active days to 14. M101 at 14:30 UTC+05:30 is 09:00 UTC. Its later false-positive review removes the speed penalty. M102 and M103 are 25 seconds apart and count as one brake. MV-02 retains zero measured km. MV-03 has an obstructed camera and an unknown alert.

### Sensitivity to the penalty curve

| Vehicle | Alpha at 80% | Default | Alpha at 120% |
|---|---|---|---|
| VEH-02 | 81.7 | 77.8 | 74.2 |
| VEH-03 | 62.5 | 59.4 | 57.2 |

Changing all four alpha values together moves VEH-02 across a possible cutoff of 80. A fixed threshold needs validation against real outcomes before it drives automated decisions.

---

# Validation and data contracts

## Part B · 6. Shadow ML plan

### Define the outcome and freeze the evidence

Predict whether a vehicle has a verified claim in the next six months. Allow reporting delays before closing labels. Track frequency per 100,000 km and cost per vehicle-year separately. Use rates by pillar, severity, duration, speed excess, night share and 30-day versus 90-day trends. Audit missingness by vendor and device class.

Freeze the inputs available at scoring time. Exclude later claim reviews, retroactive alert edits and overlapping outcome periods. Reconstruct device and plate assignments as they stood at the time.

### Validate before promotion

Compare logistic regression with boosted trees. Fit probability calibration on an earlier validation period, then test on later periods and fleets excluded from training. Track AUC, Brier score, top-decile lift and calibration by fleet, vendor, class and mileage.

For promotion, require better Brier score and lift in two later cohorts, with observed-to-expected claims between 0.9 and 1.1 in groups with enough claims. Defer if uncertainty is wide. Require independent sign-off, drift monitoring and rollback. Until then, record predictions internally alongside the deterministic score.

## Part B · 7. Engineering handoff

Partition by tenant_id. Use UTC timestamps. Keep source revisions in a restricted archive and expose only the information necessary for each role.

| Table | Key within tenant | Stored fields |
|---|---|---|
| canonical_event | vendor_id, alert_id | Fleet, vehicle, device, nullable driver and assignment evidence. Event, ingestion and processing times, source zone, revision, raw pointer, payload hash, raw and canonical type, pillar, severity, context, validity, media flag, trust, inclusion reason and mapping version. |
| feature_aggregate | vehicle_id, window start and end, feature_version, input_revision | Distance and tier, active days, uptime, queue share, stale status, supported pillars, faults, unknown and suppressed counts, pillar totals, rejected counts and source revisions. |
| score_snapshot | snapshot_id | Vehicle, aggregate reference, window, score time, mapping, feature and score versions, permissions, score, pillar values, reason codes, confidence, maturity, eligibility, release status and prior snapshot reference. |

---

# A score an operator can trace

## Part B · 7. Score API and replay

### GET /v1/vehicles/VEH-02/safeskor

The proposed API adds snapshot identity, window and timestamps to the Python output. The example below uses the demo results and illustrative service metadata. The Markdown version includes the complete payload.

| Response field | Example value |
|---|---|
| vehicle_id / safeskor | VEH-02 / 77.8 |
| window in UTC | 15 Nov 2026 00:00 up to 15 Dec 2026 00:00 |
| scored_at_utc | 15 Dec 2026 00:05:12 |
| versions | safeskor-v0.5.1 / canon-map-v0.4.0 / feat-v0.5.1 |
| exposure_km / tier | 3,100 / CAN odometer |
| data_confidence / band | 0.99 / HIGH |
| maturity / publication | MATURE / OPS_ONLY |
| insurer_ready / driver_score_eligible | false / false |
| ineligibility_reasons | SCORE_VERSION_NOT_VALIDATED |

### Why the score fell

Allocate each pillar's deduction across its event types in proportion to their contributions. Round each impact for display. These three leading reasons explain part of the total deduction.

| Event | Count | Contribution | Points deducted |
|---|---|---|---|
| ATTENTION_MICROSLEEP | 1 | 9.90 | 8.82 |
| SPEED_EXCESSIVE | 1 | 5.90 | 5.00 |
| ADAS_FORWARD_COLLISION_WARN | 1 | 5.00 | 5.00 |

### Corrections, history and replay

Use the source update time when present, then processing time, ingestion time or event time. Identical retries count once. If the latest timestamp has conflicting records, stop the batch for review. A newer revision resolves an older tie.

If an alert moves to another vehicle or window, recompute both the old and new assignments. Replay identical input with the same versions to reproduce the score. Publish corrections atomically, retain the earlier snapshot and link its replacement.

For an unknown type, archive the source, notify engineering and review the mapping. Replay affected windows after releasing a versioned rule. Keep the original decision available for audit.

### Full example response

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
    "score_version": "safeskor-v0.5.1",
    "mapping_version": "canon-map-v0.4.0",
    "feature_version": "feat-v0.5.1"
  },
  "publication_status": "OPS_ONLY",
  "safeskor": 77.8,
  "exposure_km": 3100.0,
  "exposure_tier": "TIER1_CAN_ODOMETER",
  "data_confidence": 0.99,
  "confidence_band": "HIGH",
  "score_maturity": "MATURE",
  "consent_active": true,
  "insurer_ready": false,
  "ineligibility_reasons": [
    "SCORE_VERSION_NOT_VALIDATED"
  ],
  "driver_score_eligible": false,
  "supported_pillars": [
    "ADAS_COLLISION_PROXIMITY",
    "DRIVER_ATTENTION_STATE",
    "HARSH_VEHICLE_DYNAMICS",
    "SPEEDING_COMPLIANCE"
  ],
  "unsupported_alert_pillars": [],
  "pillars": {
    "SPEEDING_COMPLIANCE": {
      "supported": true,
      "event_count": 1,
      "rejected_false_positive_count": 0,
      "weighted_contribution": 5.898,
      "pillar_risk": 20.02
    },
    "HARSH_VEHICLE_DYNAMICS": {
      "supported": true,
      "event_count": 1,
      "rejected_false_positive_count": 0,
      "weighted_contribution": 1.452,
      "pillar_risk": 5.35
    },
    "DRIVER_ATTENTION_STATE": {
      "supported": true,
      "event_count": 1,
      "rejected_false_positive_count": 0,
      "weighted_contribution": 9.902,
      "pillar_risk": 35.28
    },
    "ADAS_COLLISION_PROXIMITY": {
      "supported": true,
      "event_count": 2,
      "rejected_false_positive_count": 0,
      "weighted_contribution": 6.983,
      "pillar_risk": 27.96
    }
  },
  "reason_codes": [
    {
      "event_type": "ATTENTION_MICROSLEEP",
      "count": 1,
      "contribution": 9.9,
      "point_impact": 8.82
    },
    {
      "event_type": "SPEED_EXCESSIVE",
      "count": 1,
      "contribution": 5.9,
      "point_impact": 5.0
    },
    {
      "event_type": "ADAS_FORWARD_COLLISION_WARN",
      "count": 1,
      "contribution": 5.0,
      "point_impact": 5.0
    }
  ],
  "unmapped_alert_count": 0,
  "burst_suppressed_count": 0,
  "ops_health_alerts": []
}
```
