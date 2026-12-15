Bhagawat Karhale

# Telemetry Commissioning Exercise — Assessment Report

**Dataset integrity.** The original [bench_messages.csv](../Project%20documents/bench_messages.csv) matches Aurik’s SHA-256 checksum `793bbd70c2b4731894160775c1ee076106cfa1e888e8c2883df6a20018e6a303`.

---

## Part 1 — Signal Fundamentals

**Commissioning decision.** Investigate before using these feeds for driver scoring. AX missed one position and BL missed two. AX also reported an invalid CAN speed (R008), and BL reported zero speed during a void fix (R013).

| Gateway | Expected | Delivered | On time | Main evidence |
|---|---:|---:|---:|---|
| AX-0417 | 20 | 19 (95%) | 18 (90%) | R020 arrived 42 s late. The 09:04:00 UTC slot between R027 and R029 is missing. |
| BL-0022 | 10 | 8 (80%) | 8 (80%) | The 09:02:30 and 09:03:00 UTC slots between R017 and R024 are missing. |

### 1.1 Parameters

The simulator feeds both GNSS receivers through a splitter. Each gateway sends messages through its own cellular modem. The server adds an arrival ID and UTC receipt time at 1 s resolution. The CSV keeps the original device units and timestamps.

| Signal | Measurement and path into the message | Two ways it can mislead |
|---|---|---|
| `gnss_speed` | The GNSS receiver estimates speed over ground. The gateway sends it in each position (POS) message to one decimal place. AX uses km/h and BL uses m/s. | R009 at 20.0 m/s equals 72.0 km/h, close to R010 at 71.9 km/h. Comparing the raw numbers mixes units. R013 also shows why a zero with a void fix cannot establish a stop. |
| `can_speed_kmh` | An ECU derives wheel-based speed from rotation sensors. The lab replays CAN to AX. AX decodes J1939 PGN 65265, SPN 84 at 1/256 km/h per bit, with zero offset. It rounds to two decimals and sends the result in POS. | AX passes through special codes such as R008 at 256.00 km/h. Wheel calibration or replay scaling can also bias plausible readings such as R016. |
| `fix`, `sats`, `hdop` | The receiver supplies fix status (AX 1/0 and BL A/V for valid/invalid), the satellite count and a unitless measure of horizontal geometry. The gateway includes them in POS. | Ignoring the void status at R013 creates a false stop. Good geometry at R014 (11 satellites, HDOP 0.9) still leaves both devices exposed to any shared simulator error. |
| `rssi_dbm` | The modem measures received signal power in dBm relative to 1 mW. AX reports it in heartbeats every 60 s and BL in each POS. | Interference can increase measured power. R015 and R025 show −89 and −87 dBm around the gap, leaving radio conditions during the gap and server reachability unknown. |

The brief specifies the output fields. The exact ECU, receiver protocol and modem command are undocumented.

### 1.2 Disagreement at `09:01:45 UTC` (`R016`: `gnss_speed = 71.7 km/h`, `can_speed_kmh = 75.60 km/h`)

At R016, CAN exceeds GNSS by 3.90 km/h. Compare the gap and ratio during acceleration, cruising and deceleration. Check these predictions against the same event times on both gateways.

| Possible cause | Prediction | Observed evidence |
|---|---|---|
| Scale difference in the source or replay | The gap grows with speed and the ratio stays near 1.05. | R004, R007, R016, R023 and R027 fit this pattern within the observed spread. |
| Fixed offset | A difference of 3.90 km/h persists at low speed. | R004 differs by only 0.70 km/h. |
| Unit mix-up | Confusing m/s and km/h gives a factor of 3.6. | R009 converts to 72.0 km/h, close to R010 at 71.9 km/h. |
| A time shift between streams | The disagreement shrinks during steady cruising. | The gap persists across R010, R014, R016 and R018. |
| One bad frame | Adjacent pairs return to agreement. | R008 is an isolated extreme value. The R016 difference repeats nearby. |

**Selected moving pairs** use the measured values. Section 3.3 lists every pair and exclusion.

| Record | UTC | GNSS (km/h) | CAN (km/h) | CAN − GNSS (km/h) | CAN / GNSS |
|---|---|---:|---:|---:|---:|
| R004 | 09:00:15 | 18.2 | 18.90 | 0.70 | 1.0385 |
| R007 | 09:00:30 | 35.8 | 37.80 | 2.00 | 1.0559 |
| R014 | 09:01:30 | 72.0 | 75.60 | 3.60 | 1.0500 |
| R016 | 09:01:45 | 71.7 | 75.60 | 3.90 | 1.0544 |
| R023 | 09:03:15 | 53.8 | 56.70 | 2.90 | 1.0539 |
| R027 | 09:03:45 | 17.9 | 18.90 | 1.00 | 1.0559 |

**Conclusion.** I have high confidence in a relative difference near 5%. The median CAN/GNSS ratio is 1.050000 across 14 moving pairs. BL supports the cruise speed at R009 and R017, but both receivers share a simulator. Confidence in the cause is low. Compare the original CAN frames with the replay output and AX decoder configuration, then check the wheel calibration and simulator reference trajectory against an independent speed reference.

### 1.3 Public Sources (Part 1 & Part 4)

| Source | Type | Claim Supported |
| :--- | :--- | :--- |
| [CSS Electronics, J1939](https://www.csselectronics.com/pages/j1939-explained-simple-intro-tutorial/) | Secondary | General two-byte valid range through `0xFAFF` (`250.996 km/h`), `0xFE00–0xFEFF` error, `0xFF00–0xFFFF` not available (`256.00 km/h`). Full SAE J1939-71 PDF is paywalled. |
| [NovAtel GPRMC](https://docs.novatel.com/OEM7/Content/Logs/GPRMC.htm) and [GPGGA](https://docs.novatel.com/OEM7/Content/Logs/GPGGA.htm) | Receiver manuals | Examples of `$GPRMC` status (`A`/`V`), speed in knots, satellites used, and HDOP. Actual gateway internal NMEA/binary format is undocumented. |
| [Teltonika Networks](https://www.teltonika-networks.com/uk/blog/beyond-signal-bars-understanding-rssi-rsrp-sinr-other-key-metrics) | Vendor overview, secondary | RSSI measures wideband channel power including interference and cannot alone establish connection quality. |
| [DPDP Act 2023, section 2(t)](https://www.meity.gov.in/static/uploads/2024/02/Digital-Personal-Data-Protection-Act-2023.pdf) | Primary statute | Identifiability determines whether telemetry columns linked to drivers constitute personal data (Part 4.2). |

---

## Part 2 — Data Interpretation

### 2.1 Hand Calculation (`AX-0417` POS in `[2026-02-17 09:00:00 UTC, 2026-02-17 09:05:00 UTC)`)

- **Run window duration:** `09:00:00` (inclusive) to `09:05:00` (exclusive) = `300 s`.
- **Expected slots (`15 s` cadence on `:00, :15, :30, :45`):** `300 / 15 = 20` slots.
- **Epoch reference:** `2026-02-17 09:00:00 UTC` = `1771318800` s (`1771318800000` ms). Each subsequent slot adds `15000` ms.

| # | Expected Slot (UTC) | Expected `event_time` (ms) | Record Used | `received_utc` | Latency (s) | Status (`<= 30 s`) | Notes |
| :-: | :--- | :--- | :--- | :--- | :-: | :--- | :--- |
| 1 | `09:00:00` | `1771318800000` | `R003` | `09:00:02` | `2` | `ON_TIME` | `seq=65530` |
| 2 | `09:00:15` | `1771318815000` | `R004` | `09:00:16` | `1` | `ON_TIME` | `seq=65531` |
| 3 | `09:00:30` | `1771318830000` | `R007` | `09:00:32` | `2` | `ON_TIME` | `seq=65532` (`R006` is `HB`) |
| 4 | `09:00:45` | `1771318845000` | `R008` | `09:00:46` | `1` | `ON_TIME` | `seq=65533`, `can=256.00` |
| 5 | `09:01:00` | `1771318860000` | `R010` | `09:01:02` | `2` | `ON_TIME` | `seq=65534` |
| 6 | `09:01:15` | `1771318875000` | `R011` | `09:01:17` | `2` | `ON_TIME` | `seq=65535`; `R012` duplicate (`09:01:22`, `lat=7s`) |
| 7 | `09:01:30` | `1771318890000` | `R014` | `09:01:31` | `1` | `ON_TIME` | `seq=0` (16-bit wrap); `R015` is `HB` |
| 8 | `09:01:45` | `1771318905000` | `R016` | `09:01:48` | `3` | `ON_TIME` | `seq=1` |
| 9 | `09:02:00` | `1771318920000` | `R018` | `09:02:02` | `2` | `ON_TIME` | `seq=2` |
| 10 | `09:02:15` | `1771318935000` | `R019` | `09:02:16` | `1` | `ON_TIME` | `seq=3` |
| 11 | `09:02:30` | `1771318950000` | `R020` | `09:03:12` | `42` | **`LATE`** | `seq=4`, `buffered=1`, `42 > 30` |
| 12 | `09:02:45` | `1771318965000` | `R021` | `09:03:13` | `28` | `ON_TIME` | `seq=5`, `buffered=1`, `28 <= 30` |
| 13 | `09:03:00` | `1771318980000` | `R022` | `09:03:14` | `14` | `ON_TIME` | `seq=6`, `buffered=1`, `14 <= 30` |
| 14 | `09:03:15` | `1771318995000` | `R023` | `09:03:16` | `1` | `ON_TIME` | `seq=7` |
| 15 | `09:03:30` | `1771319010000` | `R026` | `09:03:32` | `2` | `ON_TIME` | `seq=8` (`R025` is `HB`) |
| 16 | `09:03:45` | `1771319025000` | `R027` | `09:03:46` | `1` | `ON_TIME` | `seq=9` |
| 17 | `09:04:00` | `1771319040000` | — | — | — | **`MISSING`** | `seq=10` never arrived |
| 18 | `09:04:15` | `1771319055000` | `R029` | `09:04:17` | `2` | `ON_TIME` | `seq=11` |
| 19 | `09:04:30` | `1771319070000` | `R031` | `09:04:31` | `1` | `ON_TIME` | `seq=12` (`R032` is `HB`) |
| 20 | `09:04:45` | `1771319085000` | `R033` | `09:04:47` | `2` | `ON_TIME` | `seq=13` |

**Excluded or non-primary `AX-0417` records:**
- `R001` (`POS`, `1771318785000` = `08:59:45 UTC`): Excluded — before window start `09:00:00 UTC`.
- `R035` (`POS`, `1771319100000` = `09:05:00 UTC`): Excluded — at/after exclusive window end `09:05:00 UTC`.
- `R012` (`POS`, `1771318875000` = `09:01:15 UTC`, `seq=65535`, `received_utc=09:01:22`): Duplicate of `R011` (`09:01:17`); excluded from primary slot and latency uses earliest copy `R011` (`2 s`).
- `R006, R015, R025, R032` (`HB`): Heartbeat messages, not POS schedule messages.

**Summary Totals (`AX-0417` POS):**
- Expected slots: **`20`**
- POS records in window: **`20`** (`R003..R033`, counting `R011` and `R012`)
- Unique delivered slots: **`19`**
- Duplicate records: **`1`** (`R012`)
- Missing slots: **`1`** (`09:04:00`)
- Late slots: **`1`** (`09:02:30`, `R020`, `42 s > 30 s`)
- Completeness: `19 / 20` = **`95.0%`**
- On-time completeness: `18 / 20` = **`90.0%`**

---

### 2.2 Finding: Did the Replayed Vehicle Stop at `09:01:30 UTC` (`R013`)?

**A stop is very unlikely.** The evidence points to steady travel near **~72 km/h** (`20.0 m/s`), and `R013` is an unreliable zero during a void fix on `BL-0022`.

Evidence:
- **`R013` (`BL-0022`, `09:01:30 UTC`)** explicitly reports **`fix = V` (void)**, **`sats = 3`** (below the 4-satellite minimum for a 3D solution), and **`hdop = 25.0`** (severely degraded geometry). The BL-5 manual leaves `gnss_speed` undefined when `fix = V`; here the reason for the zero is undocumented.
- **Concurrent `AX-0417` (`R014`, same instant `09:01:30 UTC`)** connected to the **same GNSS RF splitter** and CAN replay reports **`fix = 1`**, `sats = 11`, `hdop = 0.9`, **`gnss_speed = 72.0 km/h`**, and **`can_speed_kmh = 75.60 km/h`**.
- **Bracketing records on both gateways support steady cruise:** `BL-0022` reads `20.0 m/s` (`72.0 km/h`) at `09:01:00` (`R009`) and `20.1 m/s` (`72.36 km/h`) at `09:02:00` (`R017`); `AX-0417` reads `72.2 km/h` at `09:01:15` (`R011`) and `71.7 km/h` at `09:01:45` (`R016`).

---

### 2.3 Open Question: What Happened Between `09:02:15` and `09:03:30 UTC`?

**Observed timeline:**
- R019 arrives at 09:02:16 UTC. AX marks R020–R022 buffered. They arrive oldest first at 09:03:12–14 UTC, delayed 42, 28 and 14 s. The 09:02:30 UTC heartbeat is absent, consistent with AX discarding unsent heartbeats. R023 arrives live at 09:03:16 UTC.
- BL misses 09:02:30 and 09:03:00 UTC between R017 and R024. It cannot resend. We cannot tell whether the messages were generated, discarded locally or lost later.

| Explanation | Supporting evidence | Limits |
|---|---|---|
| Shared carrier, route or ingest outage | The event times of buffered AX records R020–R022 span both missing BL slots between R017 and R024. Both devices use the same carrier and server. | RSSI readings before and after the gap (R015, R017, R024 and R025) leave a transient radio outage possible. No network logs identify the point of failure. |
| Deliberate test interruption | A lab disconnect could produce exactly this sequence while the replay kept running (R020–R022). | The CSV gives no evidence of intent. |
| Independent modem or application faults | Each gateway has its own modem. A software fault can disrupt delivery without resetting system uptime. | Two separate faults must explain the overlapping gaps and recovery. |
| Gateway power cycle | A restart could interrupt transmission. | AX uptime advances 120 s between R015 and R025 and BL advances 90 s between R017 and R024, matching elapsed time. This strongly weakens the reboot hypothesis. |
| Replay or logging failure alone | A missing source or log could explain individual missing rows. | R020–R022 contain valid GNSS and CAN data. A logging gap alone leaves the AX buffering unexplained. |

**Most likely explanation.** A shared interruption fits both devices with one cause. The observed records cannot locate the failure, establish exact outage boundaries or show what happened to each missing message.

**Additional evidence needed to tell them apart:**
1. Ingest server HTTP/TCP logs and health-check metrics for `09:02:15–09:03:30 UTC`.
2. Lab test runbook / engineer log (confirming whether an uplink fault was injected).
3. Modem debug/AT logs (`AT+CREG`, PDP context drops, TCP retransmit timeouts) and carrier SIM PDP session logs.

---

### 2.4 Issue Log (Other Data-Quality Issues)

| Record IDs | Issue | Distortion if Missed | How Handled |
| :--- | :--- | :--- | :--- |
| R008 | CAN shows 256.00 km/h, consistent with the unavailable code 0xFFFF. | A spurious maximum ratio of 4.73 and false speed events. | Keep delivery evidence and exclude the speed pair. |
| R011, R012 | Same event and sequence, received 5 s apart. A retry is plausible. | Double counting. | Use R011, the first receipt. |
| R005, R017, R030 | BL latency is −1 s. Small clock drift and receipt rounding could explain this. | A strict rejection would undercount delivery. | Count as on time under the stated rule and flag for clock review. |
| R027, R029 | Sequence jumps from 9 to 11. | A missing interval could hide a brake. | Mark 09:04:00 UTC missing. |
| R011, R014 | Sequence wraps from 65535 to 0. | A false reset or false gap. | Order by UTC event time and account for the 16-bit wrap. |
| R001, R034, R035 | Events fall outside the half-open run window. | Counting the end boundary adds an extra slot. | Exclude all three by event time. |
| R003, R029, R031, R033 | GNSS measures 0.3–0.8 km/h while CAN reads 0.00 km/h. | Near-zero speeds distort the ratio. | Use the 5.0 km/h threshold. |
| R009, R010 | BL reports local time and m/s. AX reports epoch milliseconds and km/h. | Interpreting BL time as UTC reduces calculated latency by 7,200 s. The speed scale differs by 3.6. | Subtract 2 h from BL time and multiply its speed by 3.6. |

## Part 3 — Implementation and Traceability

### Environment, Versions, and Exact Command
- **Language:** Python `3.14.4`
- **Libraries:** `pandas 3.1.2`, `pytest 9.2.0`
- [Python script](bhagawat_karhale_telemetry_check.py) · [Tests](bhagawat_karhale_test_telemetry_check.py) · [Custom CSV](bhagawat_karhale_synthetic_edge_cases.csv)
- **Exact command from the project root**
```powershell
.\.venv\Scripts\python.exe track1_telemetry\bhagawat_karhale_telemetry_check.py "Project documents\bench_messages.csv"
```

### Exact Unedited Outputs (3.1, 3.2, 3.3)

```text
=== 3.1 DELIVERY SUMMARY ===
device_id  expected_slots  rows_in_window  unique_delivered  duplicate_rows  missing_slots  late_slots  completeness_pct  on_time_pct
  AX-0417              20              20                19               1              1           1              95.0         90.0
  BL-0022              10               8                 8               0              2           0              80.0         80.0

=== 3.2 SLOT EVIDENCE TABLE ===
device_id             slot_utc  status primary_msg_id duplicate_msg_ids latency_s
  AX-0417 2026-02-17T09:00:00Z ON_TIME           R003                           2
  AX-0417 2026-02-17T09:00:15Z ON_TIME           R004                           1
  AX-0417 2026-02-17T09:00:30Z ON_TIME           R007                           2
  AX-0417 2026-02-17T09:00:45Z ON_TIME           R008                           1
  AX-0417 2026-02-17T09:01:00Z ON_TIME           R010                           2
  AX-0417 2026-02-17T09:01:15Z ON_TIME           R011              R012         2
  AX-0417 2026-02-17T09:01:30Z ON_TIME           R014                           1
  AX-0417 2026-02-17T09:01:45Z ON_TIME           R016                           3
  AX-0417 2026-02-17T09:02:00Z ON_TIME           R018                           2
  AX-0417 2026-02-17T09:02:15Z ON_TIME           R019                           1
  AX-0417 2026-02-17T09:02:30Z    LATE           R020                          42
  AX-0417 2026-02-17T09:02:45Z ON_TIME           R021                          28
  AX-0417 2026-02-17T09:03:00Z ON_TIME           R022                          14
  AX-0417 2026-02-17T09:03:15Z ON_TIME           R023                           1
  AX-0417 2026-02-17T09:03:30Z ON_TIME           R026                           2
  AX-0417 2026-02-17T09:03:45Z ON_TIME           R027                           1
  AX-0417 2026-02-17T09:04:00Z MISSING                                           
  AX-0417 2026-02-17T09:04:15Z ON_TIME           R029                           2
  AX-0417 2026-02-17T09:04:30Z ON_TIME           R031                           1
  AX-0417 2026-02-17T09:04:45Z ON_TIME           R033                           2
  BL-0022 2026-02-17T09:00:00Z ON_TIME           R002                           0
  BL-0022 2026-02-17T09:00:30Z ON_TIME           R005                          -1
  BL-0022 2026-02-17T09:01:00Z ON_TIME           R009                           1
  BL-0022 2026-02-17T09:01:30Z ON_TIME           R013                           0
  BL-0022 2026-02-17T09:02:00Z ON_TIME           R017                          -1
  BL-0022 2026-02-17T09:02:30Z MISSING                                           
  BL-0022 2026-02-17T09:03:00Z MISSING                                           
  BL-0022 2026-02-17T09:03:30Z ON_TIME           R024                           0
  BL-0022 2026-02-17T09:04:00Z ON_TIME           R028                           1
  BL-0022 2026-02-17T09:04:30Z ON_TIME           R030                          -1

=== 3.2 POS RECORDS NOT USED ===
msg_id device_id            event_utc         received_utc                        reason
  R001   AX-0417 2026-02-17T08:59:45Z 2026-02-17T08:59:47Z    OUT_OF_WINDOW_BEFORE_START
  R012   AX-0417 2026-02-17T09:01:15Z 2026-02-17T09:01:22Z             DUPLICATE_OF_R011
  R034   BL-0022 2026-02-17T09:05:00Z 2026-02-17T09:05:00Z OUT_OF_WINDOW_AT_OR_AFTER_END
  R035   AX-0417 2026-02-17T09:05:00Z 2026-02-17T09:05:02Z OUT_OF_WINDOW_AT_OR_AFTER_END

=== 3.3 AX-0417 SPEED RATIO SUMMARY ===
n_used=14 | median=1.05 | minimum=1.038462 | maximum=1.055866

=== 3.3 AX-0417 SPEED RATIO EVIDENCE TABLE ===
msg_id             slot_utc gnss_speed can_speed_kmh    ratio included                     exclusion_reason
  R003 2026-02-17T09:00:00Z        0.4          0.00                no          stationary_gnss_below_5_kmh
  R004 2026-02-17T09:00:15Z       18.2         18.90 1.038462      yes                                     
  R007 2026-02-17T09:00:30Z       35.8         37.80 1.055866      yes                                     
  R008 2026-02-17T09:00:45Z       54.1        256.00                no invalid_can_speed_j1939_out_of_range
  R010 2026-02-17T09:01:00Z       71.9         75.60 1.051460      yes                                     
  R011 2026-02-17T09:01:15Z       72.2         75.60 1.047091      yes                                     
  R012 2026-02-17T09:01:15Z       72.2         75.60                no                    duplicate_of_R011
  R014 2026-02-17T09:01:30Z       72.0         75.60 1.050000      yes                                     
  R016 2026-02-17T09:01:45Z       71.7         75.60 1.054393      yes                                     
  R018 2026-02-17T09:02:00Z       72.3         75.60 1.045643      yes                                     
  R019 2026-02-17T09:02:15Z       72.1         75.60 1.048544      yes                                     
  R020 2026-02-17T09:02:30Z       71.8         75.60 1.052925      yes                                     
  R021 2026-02-17T09:02:45Z       72.0         75.60 1.050000      yes                                     
  R022 2026-02-17T09:03:00Z       72.4         75.60 1.044199      yes                                     
  R023 2026-02-17T09:03:15Z       53.8         56.70 1.053903      yes                                     
  R026 2026-02-17T09:03:30Z       36.1         37.80 1.047091      yes                                     
  R027 2026-02-17T09:03:45Z       17.9         18.90 1.055866      yes                                     
  R029 2026-02-17T09:04:15Z        0.3          0.00                no          stationary_gnss_below_5_kmh
  R031 2026-02-17T09:04:30Z        0.8          0.00                no          stationary_gnss_below_5_kmh
  R033 2026-02-17T09:04:45Z        0.5          0.00                no          stationary_gnss_below_5_kmh
```

**Definition & justification of "valid" (Part 3.3):**
1. **Scheduled primary slot copy only:** Off-schedule rows (`OFF_SCHEDULE`) and duplicates (`R012`) are excluded so off-cadence messages or retransmissions do not skew the median.
2. **GNSS quality screen.** These conservative cutoffs reject weak geometry. They are analysis choices beyond the manual’s fix flag. Require `fix == "1"`, finite `sats >= 4` (minimum for 3D solution), finite `0 < hdop <= 10.0`, and finite `gnss_speed >= 0.0` (blank `sats`/`hdop` are treated as invalid rather than passed silently).
3. **CAN validity.** Use finite values from 0 through 64255/256 km/h. Both 0xFAFF and 0xFB00 round to 251.00 km/h. Exclude that ambiguous reading and request the raw bytes. Higher readings such as R008 are outside the assumed range.
4. **Moving filter (`gnss_speed >= 5.0 km/h`)** excludes R003, R029, R031 and R033. Their GNSS readings are 0.3–0.8 km/h and CAN reads zero. Including them would add four zero ratios to the moving sample.

---

### 3.4 Edge-Case Checks

Eight cases test seven failure modes. The [custom CSV](bhagawat_karhale_synthetic_edge_cases.csv) supplies the first case and the input template for several others.

| Test | Why it matters |
|---|---|
| Out-of-order copies and invalid speeds | T004 arrived before T003. T005–T007 cover a lost fix, a reserved speed and the 5.0 km/h cutoff. |
| Latency and UTC rollover | Exactly 30 s counts as on time, 31 s is late. Conversion can move an event to the previous date. |
| Rounded CAN limit | 250.99 km/h is accepted, 251.00 km/h is ambiguous and 251.01 km/h is rejected. |
| Millisecond precision | A 1 ms difference must stay visible in the exclusion evidence. |
| Partial window | Starting analysis between slots must preserve the gateway schedule. |
| Duplicate message ID | Reused IDs make a raw record ambiguous. |
| Empty file and header-only CSV | Each produces 30 missing slots, zero usable ratios and all seven evidence columns. |

**Test run from the project root**
```powershell
.\.venv\Scripts\python.exe -m pytest track1_telemetry\bhagawat_karhale_test_telemetry_check.py -q -p no:cacheprovider
```
```text
........                                                                 [100%]
8 passed in 2.64s
```

---

### 3.5 Worked Trace: `AX-0417` Median Speed Ratio (`1.050000`)

1. **Input filtering & parsing (`AX-0417` POS):** Load all 35 data records plus the header. Filter `device_id == "AX-0417"` and `msg_type == "POS"` (`22` rows). Convert integer string `event_time` (Unix epoch ms) to UTC (`datetime.fromtimestamp(ms / 1000.0, tz=UTC)`).
2. **Windowing (`[2026-02-17T09:00:00Z, 2026-02-17T09:05:00Z)`):** `R001` (`1771318785000` -> `08:59:45Z`) and `R035` (`1771319100000` -> `09:05:00Z`, end-exclusive) are dropped, leaving `20` in-window rows.
3. **De-duplication by earliest `received_utc`:** `09:01:15Z` has two rows (`R011` arrived `09:01:17Z`; `R012` arrived `09:01:22Z`). `R011` is primary; `R012` is excluded (`duplicate_of_R011`).
4. **Validity & unit handling:** `AX-0417` `gnss_speed` is natively in `km/h` (no unit conversion needed) and `can_speed_kmh` is in `km/h`.
   - `R008`: `gnss_speed = 54.1`, `can_speed_kmh = 256.00` (> `64255 / 256 = 250.99609375 km/h` assumed J1939 upper bound; corresponds to `65535 / 256 = 255.996 -> 256.00`, `0xFFFF` Not Available) -> excluded (`invalid_can_speed_j1939_out_of_range`).
   - `R003` (`0.4`), `R029` (`0.3`), `R031` (`0.8`), `R033` (`0.5`) -> all `< 5.0 km/h` -> excluded (`stationary_gnss_below_5_kmh`).
5. **Compute ratios for `n_used = 14` valid moving rows (`can_speed_kmh / gnss_speed`) and sort ascending:**
   - 1. `R004`: `18.90 / 18.2 = 1.0384615`
   - 2. `R022`: `75.60 / 72.4 = 1.0441989`
   - 3. `R018`: `75.60 / 72.3 = 1.0456432`
   - 4. `R011`: `75.60 / 72.2 = 1.0470914`
   - 5. `R026`: `37.80 / 36.1 = 1.0470914`
   - 6. `R019`: `75.60 / 72.1 = 1.0485437`
   - **7. `R014`: `75.60 / 72.0 = 1.0500000`**
   - **8. `R021`: `75.60 / 72.0 = 1.0500000`**
   - 9. `R010`: `75.60 / 71.9 = 1.0514604`
   - 10. `R020`: `75.60 / 71.8 = 1.0529248`
   - 11. `R023`: `56.70 / 53.8 = 1.0539033`
   - 12. `R016`: `75.60 / 71.7 = 1.0543933`
   - 13. `R007`: `37.80 / 35.8 = 1.0558659`
   - 14. `R027`: `18.90 / 17.9 = 1.0558659`
6. **Final value:** With `n = 14` (even), median = average of 7th and 8th values = `(1.050000 + 1.050000) / 2` = **`1.05`** (`1.050000`).

---

## Part 4 — Driver Score Impact and Personal Data

### 4.1 Score Impact

**Records in this dataset that create false events or hide real ones under naive rules:**
1. **False speeding — `R008` (`AX-0417`):** `can_speed_kmh = 256.00 km/h` (J1939 `0xFFFF` Not Available) would trigger a false event for any limit below that reading.
2. **Possible false speeding.** With a hypothetical 75 km/h limit, R016 CAN at 75.60 km/h triggers the rule while GNSS at 71.7 km/h does not. Both exceed 70 km/h. Neither the actual limit nor the true speed is recorded.
3. **False harsh braking — `R008 -> R010` (`AX-0417`):** Naive consecutive speed drop from `256.00` to `75.60 km/h` in 15 s implies `-12.0 km/h/s` (`-3.34 m/s^2`) phantom emergency braking.
4. **False harsh braking & launch — `R009 -> R013 -> R017` (`BL-0022`):** Void-fix `0.0 m/s` at `R013` creates a `72.0 -> 0.0 -> 72.36 km/h` plunge (`-2.4 km/h/s` over the first `30 s`) and rebound surge inside a `60 s` span while nearby samples suggest about `72 km/h`.
5. **Possible missed braking.** BL falls from 72.36 to 36.36 km/h in 90 s (R017 to R024). AX CAN falls from 18.90 to 0.00 km/h in 30 s (R027 to R029). Both gaps can hide a short hard brake. Neither proves one occurred.
6. **Missed peaks.** A brake and recovery between R019 and R020 can leave similar readings 15 s apart. A brief speeding event may also fall between samples.

**Rules to enforce before any event enters a driver's score:**
- Reject J1939 special indicators (`can_speed_kmh > 250.996 km/h` or `< 0`) and require GNSS fix validity (`fix == 1/A`, `sats >= 4`, `hdop <= 10.0`).
- Require a verified road limit and driver assignment. Flag disagreements like R016 for review. Use higher-rate evidence before scoring harsh braking.
- Group by device and event time. Keep the earliest receipt (R011 over R012), then order by event time so R020–R022 retain their original spacing.
- Refuse acceleration/braking event calculation across missing-slot gaps (`dt > 1 × cadence`), and route coverage gaps to a separate **Data Confidence** indicator rather than driver behavior.

**What this feed cannot tell you about braking at all (and why):**
- **True peak deceleration (`g`-force) and duration:** `15 s` / `30 s` snapshots only yield average speed change over wide windows, never the peak `1–3 s` deceleration spike of harsh braking.
- **Brake actuation vs coasting/grade/engine braking:** There is no brake-pedal switch status, ABS/ESC trigger, or high-rate IMU longitudinal accelerometer.
- **Traffic/safety context:** Without forward distance/TTC, signal state, road slope, or camera evidence, even confirmed deceleration cannot separate reckless tailgating from defensive emergency avoidance.

---

### 4.2 Personal data (India DPDP Act, 2023)

Under section 2(t) of the [DPDP Act](https://www.meity.gov.in/static/uploads/2024/02/Digital-Personal-Data-Protection-Act-2023.pdf), the question is whether the data relates to an identifiable individual. A device ID can link a vehicle to a driver through a shift roster. Message IDs and exact event and receipt times can link speeds back to a trip. Once linked, the position quality fields, message type, sequence, buffering, signal and uptime can form part of that record. Uptime measures time since power-up. Shift times require separate evidence.

Give analysts rotating vehicle tokens, coarser timestamps and only the fields needed for their task. Restrict the identity lookup separately. For authorised insurer access, aggregate by scoring window, suppress small groups and omit raw IDs, precise times and diagnostics. This reduces the chance of reconstructing trips.

## Verification Note (5 Points)

AI suggested checking the J1939 range instead of filtering only 256.00 km/h. The secondary guide above gives 64255 as the usual two-byte upper bound. Applying the brief’s scale gives 250.99609375 km/h. The next code gives 251.00 km/h, identical after rounding. The boundary test accepts 250.99 km/h, flags 251.00 km/h as ambiguous and rejects 251.01 km/h. R008 and synthetic T006 remain excluded.

---

## Approximate Time Spent

| Part | Approximate Time |
| :--- | :--- |
| Part 1 — Signal fundamentals & sources | ~1.2 h |
| Part 2 — Hand math & data interpretation | ~1.1 h |
| Part 3 — Code, edge-case checks & trace | ~1.5 h |
| Part 4 — Score impact & DPDP Act 2023 | ~0.4 h |
| Review & verification note | ~0.3 h |
| **Total** | **~4.5 h** |
