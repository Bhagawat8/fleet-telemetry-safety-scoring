Bhagawat Karhale

# Telemetry Commissioning Exercise — Assessment Report

**Dataset integrity.** The original [bench_messages.csv](../Project%20documents/bench_messages.csv) matches Aurik’s SHA-256 checksum `793bbd70c2b4731894160775c1ee076106cfa1e888e8c2883df6a20018e6a303`.

---

## Part 1 — Signal Fundamentals

**Bench decision.** Neither gateway delivered every expected position. AX delivered 19 of 20 slots, with 18 on time. BL delivered 8 of 10, all on time. Investigate the shared gap (R019–R024), the missing AX slot between R027 and R029 and the speed discrepancies before using this feed for scoring.

### 1.1 Parameters

Both gateways transmit via cellular modems to the lab ingest server, which stamps `received_utc` (1 s NTP resolution), assigns arrival-order `msg_id`, and stores raw payloads without unit or timezone conversion.

1. **`gnss_speed`**
   - **(a) Measures & unit:** Horizontal speed over ground (SOG); reported in **km/h** (1 decimal) on `AX-0417` and **m/s** (1 decimal) on `BL-0022`.
   - **(b) Origin:** Computed inside each gateway's onboard GNSS receiver from satellite Doppler/PVT solutions driven by the shared RF simulator and splitter.
   - **(c) Path into CSV:** GNSS receiver sentence (e.g., `$GPRMC` speed in knots) -> gateway firmware unit conversion -> cellular POS message -> stored unnormalized by ingest server.
   - **(d) Two ways face value misleads:** *(1) Cross-device unit trap:* `BL-0022` `R009` (`20.0 m/s`) equals `72.0 km/h`, matching `AX-0417` `R010` (`71.9 km/h`), yet raw numbers look 3.6x slower. *(2) Void-fix zero & parked jitter:* `R013` outputs `0.0 m/s` under `fix=V` during a `72 km/h` cruise (`R014`), whereas stationary records show `0.2–0.8 km/h` GNSS drift (`R003, R029, R031, R033`).

2. **`can_speed_kmh`**
   - **(a) Measures & unit:** Wheel-based vehicle speed in **km/h** (2 decimals); `AX-0417` only.
   - **(b) Origin:** Vehicle powertrain/ABS/transmission ECU reading wheel-speed sensors, broadcast on CAN as SAE J1939 PGN `65265` (`CCVS1`), SPN `84` (via CAN replay tool).
   - **(c) Path into CSV:** CAN replay -> `AX-0417` CAN port -> gateway decodes raw 16-bit SPN `84` at `1/256 km/h per bit` (offset `0`, rounded to 2 decimals, **no validity check**) -> POS payload -> stored raw.
   - **(d) Two ways face value misleads:** *(1) Undetected J1939 special indicators:* `R008` shows `256.00 km/h` (`65535 / 256 = 255.996 -> 256.00`), which is raw `0xFFFF` ("Not Available"), not physical speed. *(2) Calibration / tire-circumference bias:* Wheel-speed over-reads true ground speed by ~5% across moving points (`75.60` vs `~72.0 km/h` in `R016`).

3. **`fix`, `sats`, and `hdop` (treated as one group)**
   - **(a) Measures & units:** GNSS solution validity (`fix`: `1/0` on `AX-0417`, `A/V` on `BL-0022`), satellites used in solution (`sats`: integer count), and Horizontal Dilution of Precision (`hdop`: unitless geometry multiplier).
   - **(b) Origin:** Computed internally by each gateway's GNSS receiver baseband/navigation engine.
   - **(c) Path into CSV:** Receiver NMEA/PVT status sentences (`$GPRMC` status, `$GPGGA`/`$GPGSA` satellites and HDOP) -> POS payload -> stored verbatim.
   - **(d) Two ways face value misleads:** *(1) Reading speed without checking `fix`:* Trusting `R013` (`0.0 m/s`) while ignoring `fix=V`, `sats=3` (<4 required), and `hdop=25.0` creates a phantom stop. *(2) Assuming low HDOP guarantees independent accuracy:* Both receivers share one RF simulator splitter—`R014` (`11` sats, `hdop=0.9`) cannot rule out an upstream simulator bias, while `BL-0022` still drops to `V` at `R013`.

4. **`rssi_dbm`**
   - **(a) Measures & unit:** Cellular Received Signal Strength Indicator in **dBm** (relative to 1 mW; values closer to `0`, e.g., `-87 dBm`, are stronger than `-95 dBm`).
   - **(b) Origin:** Measured by each gateway's cellular modem RF front-end (1-dBm resolution reporting, since both even and odd values `-87` to `-95` appear rather than 2-dBm `AT+CSQ` steps).
   - **(c) Path into CSV:** Attached to `AX-0417` `HB` messages every 60 s (`R006, R015, R025, R032`) and every `BL-0022` `POS` message -> uplink -> stored raw.
   - **(d) Two ways face value misleads:** *(1) Wideband power includes interference:* Unlike LTE RSRP, RSSI includes channel noise, so moderate power does not guarantee usable throughput. *(2) Healthy RF outside a gap does not prove end-to-end availability:* `AX-0417` reads `-89 dBm` (`R015`) before and `-87 dBm` (`R025`) after the `09:02:15–09:03:30` outage, proving neither radio conditions inside the gap nor server reachability.

---

### 1.2 Disagreement at `09:01:45 UTC` (`R016`: `gnss_speed = 71.7 km/h`, `can_speed_kmh = 75.60 km/h`)

**Investigation method:** Compare `can_speed_kmh / gnss_speed` and `can_speed_kmh - gnss_speed` across the full speed ramp (stationary, acceleration, cruise, deceleration), cross-check against the second receiver (`BL-0022`) sharing the same GNSS RF feed, and inspect sequence/timing consistency.

**Candidate causes and predictions:**
1. **Constant proportional wheel-speed scale factor (wheel or replay calibration):** Predicts `can_speed_kmh = 0.00` when stopped, and a constant ~`1.05` ratio across *all* moving speeds (`18.90/18`, `37.80/36`, `56.70/54`, `75.60/72`), while additive differences (`can - gnss`) grow linearly with speed.
2. **Fixed additive CAN offset (+3.9 km/h):** Predicts a constant `+3.9 km/h` gap at low, medium, and high speeds (including when stopped).
3. **Unit conversion error (e.g., knots, mph, or m/s):** Predicts ratios of `1.852`, `1.609`, or `3.6` (or their reciprocals), not `~1.05`.
4. **CAN vs GNSS timestamp skew / replay offset:** Predicts agreement during steady cruise (`R016` is in steady `72 km/h` cruise) and large disagreement during acceleration (`R004, R007`) and deceleration (`R023, R026, R027`).
5. **Single-frame CAN fault / glitch:** Predicts an isolated spike (like `R008` at `256.00`) while neighboring `72 km/h` records agree.

**What the data shows**

| Record | UTC | `gnss_speed` (km/h) | `can_speed_kmh` (km/h) | `CAN - GNSS` | `CAN / GNSS` | Pattern |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| `R003` | `09:00:00` | `0.4` | `0.00` | `-0.40` | — | Stationary GNSS jitter |
| `R004` | `09:00:15` | `18.2` | `18.90` | `+0.70` | `1.0385` | `18 × 1.05 = 18.90` |
| `R007` | `09:00:30` | `35.8` | `37.80` | `+2.00` | `1.0559` | `36 × 1.05 = 37.80` |
| `R008` | `09:00:45` | `54.1` | `256.00` | Invalid | Invalid | J1939 `0xFFFF` N/A |
| `R010` | `09:01:00` | `71.9` | `75.60` | `+3.70` | `1.0515` | `72 × 1.05 = 75.60` |
| `R014` | `09:01:30` | `72.0` | `75.60` | `+3.60` | `1.0500` | `72 × 1.05 = 75.60` |
| `R016` | `09:01:45` | `71.7` | `75.60` | `+3.90` | `1.0544` | Target record |
| `R023` | `09:03:15` | `53.8` | `56.70` | `+2.90` | `1.0539` | `54 × 1.05 = 56.70` |
| `R026` | `09:03:30` | `36.1` | `37.80` | `+1.70` | `1.0471` | `36 × 1.05 = 37.80` |
| `R027` | `09:03:45` | `17.9` | `18.90` | `+1.00` | `1.0559` | `18 × 1.05 = 18.90` |

- **Additive offset rejected:** The difference scales linearly with speed (`+0.70` at 18 km/h, `+2.00` at 36 km/h, `+3.60–3.90` at 72 km/h, `0.00` when stopped).
- **Unit error, time skew, and isolated glitch rejected:** The +5% ratio holds across steady cruise (`R010–R022`, corroborated by `BL-0022` `R009/R017` at `72.0` and `72.36 km/h`) as well as acceleration and braking. Across all 14 valid moving pairs, the median ratio is **`1.050000`**.
- **Conclusion and confidence:** **High confidence** in a systematic ~5% relative scale bias between CAN and GNSS, **moderate residual uncertainty** on which side carries the offset (e.g., OEM speedometer margin/tire-size calibration on the original CAN log vs replay tool/simulator scaling) until raw drive logs, gateway decoder configs, and simulator trajectory settings are compared.

---

### 1.3 Public Sources (Part 1 & Part 4)

| Source | Type | Claim Supported |
| :--- | :--- | :--- |
| [CSS Electronics, J1939](https://www.csselectronics.com/pages/j1939-explained-simple-intro-tutorial/) | Secondary | General two-byte valid range through `0xFAFF` (`250.996 km/h`), `0xFE00–0xFEFF` error, `0xFF00–0xFFFF` not available (`256.00 km/h`). Full SAE J1939-71 PDF is paywalled. |
| [NovAtel GPRMC](https://docs.novatel.com/OEM7/Content/Logs/GPRMC.htm) and [GPGGA](https://docs.novatel.com/OEM7/Content/Logs/GPGGA.htm) | Receiver manuals | Examples of `$GPRMC` status (`A`/`V`), speed in knots, satellites used, and HDOP. Actual gateway internal NMEA/binary format is undocumented. |
| **U.S. GPS.gov (`gps.gov`)** | Primary government reference | HDOP quantifies horizontal satellite geometry dilution (`Position Error = DOP × UERE`). |
| **UNECE Regulation No. 39 (`unece.org`)** | Primary regulatory standard | Permits positive speedometer over-read (`0 <= V1 - V2 <= 0.1*V2 + 4 km/h`), consistent with ~5% wheel-speed scale margins. |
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

**Candidate explanations evaluated against the data:**

| Explanation | Supporting Records / Evidence | Weakening Records / Gaps | Verdict |
| :--- | :--- | :--- | :--- |
| **1. Ingest server / IP route outage (`~09:02:17–09:03:11`)** | Simultaneous drop and recovery across two distinct manufacturers on separate SIMs; `AX-0417` `rssi_dbm` stays healthy (`-89` `R015`, `-87` `R025`); zero device reboots. | No server logs or external device traffic captured in CSV. | **Plausible & favoured (with #2)** |
| **2. Deliberate lab uplink test (RF shield / firewall toggle)** | Matches commissioning context testing `Link unavailable` behavior (`AX` buffers/flushes `R020–R022`, `BL` discards `09:02:30` & `09:03:00`) while GNSS/CAN replay continues (`71.8–72.4 km/h`). | Indistinguishable from accidental server/network drop without lab log. | **Plausible & favoured (with #1)** |
| **3. Shared cellular carrier / local cell-site drop** | Both SIMs share one carrier (`Uplink`); `BL-0022` already read marginal `-95 dBm` (`R017`) before and `-94 dBm` (`R024`) after. | `AX-0417` showed clean `-89`/`-87 dBm` on both sides and flushed all 3 buffered frames cleanly 1 s apart (`09:03:12–14`). | **Possible, less likely** |
| **4. Gateway crash / reboot (Ruled out)** | — | `uptime_s` increments continuously (`AX`: `3690 -> 3810` `R015->R025`; `BL`: `5520 -> 5610` `R017->R024`). | **Ruled out** |
| **5. GNSS/CAN replay failure (Ruled out)** | — | Buffered `R020–R022` contain valid `fix=1`, `sats=11–12`, `hdop=0.8–0.9`, and `75.60 km/h` CAN speed. | **Ruled out** |

**Favoured conclusion & uncertainty:** A **shared uplink/endpoint interruption external to both gateways** (ingest server/route outage or deliberate lab uplink disconnect, rather than independent modem crashes or replay loss). Because CSV data cannot tell apart a server pause, carrier packet-core drop, and RF/firewall switch, uncertainty is stated explicitly.

**Additional evidence needed to tell them apart:**
1. Ingest server HTTP/TCP logs and health-check metrics for `09:02:15–09:03:30 UTC`.
2. Lab test runbook / engineer log (confirming whether an uplink fault was injected).
3. Modem debug/AT logs (`AT+CREG`, PDP context drops, TCP retransmit timeouts) and carrier SIM PDP session logs.

---

### 2.4 Issue Log (Other Data-Quality Issues)

| Record IDs | Issue | Distortion if Missed | How Handled |
| :--- | :--- | :--- | :--- |
| `R008` (`AX-0417`) | `can_speed_kmh = 256.00` (raw J1939 `0xFFFF` = `65535/256 = 255.996 -> 256.00` "Not Available") while `gnss_speed = 54.1 km/h`. | Inflates max speed ratio to `4.73`, triggers false speeding and false harsh braking (`256 -> 75.6 km/h`). | Exclude CAN values outside SAE J1939 valid range `[0, 250.9961 km/h]` (`0x0000–0xFAFF`). |
| `R011`, `R012` (`AX-0417`) | Exact duplicate resend (`seq=65535`, `09:01:15`) received 5 s later (`R012` `09:01:22`, `lat=7s`) consistent with a missed acknowledgement. | Double-counts slot delivery/event counts and biases median speed ratio toward repeated slot. | Group by `(device_id, event_time_utc)`, pick earliest `received_utc` (`R011`), log `R012` as duplicate. |
| `R005, R017, R030` (`BL-0022`) | Negative latency (`-1.0 s`) consistent with small device clock drift and server timestamp resolution. | Triggers negative-latency crashes or misclassifies clock drift as future-dated corruption. | Convert fixed `UTC+02:00` to UTC accurately; allow small negative latencies (`<= 30 s`) as `ON_TIME` while flagging drift. |
| `R029` & gap at `09:04:00` (`AX-0417`) | `seq` jumps `9` (`R027`) -> `11` (`R029`, `buffered=0`); `seq=10` (`09:04:00`) missing without buffering. | Masks gap during deceleration (`18.90 -> 0.00 km/h`) and understates transmission loss if `buffered=0` assumed lossless. | Generate expected UTC slots independently of `seq`; mark `09:04:00` `MISSING` and audit `seq` continuity. |
| `R011 -> R014` (`AX-0417`) | Unsigned 16-bit `seq` wraps `65535 -> 0`. | Naive `seq` ordering/diff checks fail or look like a device reboot/reset. | Never assume monotonic `seq`; use `event_time_utc` for windowing/ordering and `uptime_s` for reboot detection. |
| `R001, R034, R035` | Out-of-window events: `R001` (`08:59:45`), `R034`/`R035` (`09:05:00` exact upper boundary). | Inclusive upper bound or windowing by `received_utc` can distort counts. R020 arrived 42 s late but remains inside this window. | Enforce strict half-open interval `[09:00:00, 09:05:00)` on converted `event_time_utc`. |
| `R002, R003, R028–R035` | Stationary GNSS speed noise (`0.1–0.2 m/s` / `0.2–0.8 km/h`) while `can_speed_kmh = 0.00`. | Zero ratios pull the median down. A zero denominator would be undefined. | Exclude stationary points (`gnss_speed < 5.0 km/h`) from speed-ratio calculations (`3.3`). |
| All `BL-0022` vs `AX-0417` | Heterogeneous schema semantics: `event_time` (`UTC+02:00` string vs epoch ms), `gnss_speed` (`m/s` vs `km/h`), `fix` (`A/V` vs `1/0`). | Direct numeric/timestamp comparison gives invalid latencies (`+7200 s`) and 3.6× speed errors. | Apply explicit per-device normalization dictionary from Device Notes at ingest. |

---

## Part 3 — Implementation and Traceability

### Environment, Versions, and Exact Command
- **Language:** Python `3.14.4`
- **Libraries:** `pandas 3.1.2`, `pytest 9.2.0`
- **Code file:** `track1_telemetry/bhagawat_karhale_telemetry_check.py`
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
4. **Moving filter (`gnss_speed >= 5.0 km/h`):** Eliminates low-speed GNSS Doppler drift (`0.2–0.8 km/h`) while parked (`can_speed_kmh = 0.00`).

---

### 3.4 Edge-Case Checks

Six automated checks in `track1_telemetry/bhagawat_karhale_test_telemetry_check.py` verify realistic failure modes:

| Check | What It Verifies & Why Chosen |
| :--- | :--- |
| 1. `test_synthetic_csv_multi_edge_cases` *(uses `bhagawat_karhale_synthetic_edge_cases.csv`)* | Out-of-order CSV arrival (late buffered `T003` before primary `T004`), boundary exclusion (`08:59:45` & `09:01:00`), `AX` `fix=0` (`T005`), J1939 Error `254.00` (`0xFE00`, `T006`), `4.9 km/h` stationary filter (`T007`), and `-2 s` clock drift (`T002`). |
| 2. `test_latency_boundary_utc_rollover_and_empty_valid_ratios` | Exact `30 s` vs `31 s` on-time threshold, `BL-0022` `UTC+02:00` midnight date rollover (`01:59:30 -> 23:59:30Z` prior day), exclusion of off-schedule and blank `sats`/`hdop` rows from ratios, and safe empty stats (`n_used=0`, `None`). |
| 3. `test_rounded_can_boundary` | Ensures J1939 `250.99` is accepted, `251.00` (ambiguous collision between `0xFAFF` and `0xFB00`) is flagged `ambiguous_can_speed_after_rounding`, and `251.01` is rejected. |
| 4. `test_off_schedule_milliseconds` | Verifies 1 ms timing offset (`1771318800001 ms`) is caught as `OFF_SCHEDULE` while preserving exact sub-second `event_utc` in audit evidence. |
| 5. `test_partial_window_keeps_clock_alignment` | Verifies slot schedules stay aligned to `:00/:15/:30/:45` and `:00/:30` even when analysis starts off-boundary (`09:00:01Z`). |
| 6. `test_duplicate_record_id` | Rejects duplicate `msg_id` values (`ValueError`) to protect raw record traceability. |

**Custom CSV built (`track1_telemetry/bhagawat_karhale_synthetic_edge_cases.csv`):**
```csv
msg_id,received_utc,device_id,msg_type,event_time,seq,buffered,fix,sats,hdop,gnss_speed,can_speed_kmh,rssi_dbm,uptime_s
T001,2026-02-17T08:59:46Z,AX-0417,POS,1771318785000,100,0,1,11,0.9,20.0,21.00,,
T002,2026-02-17T08:59:58Z,BL-0022,POS,2026-02-17 11:00:00,,,A,10,1.0,10.0,,-91,100
T003,2026-02-17T09:00:35Z,AX-0417,POS,1771318800000,101,1,1,11,0.9,40.0,42.00,,
T004,2026-02-17T09:00:02Z,AX-0417,POS,1771318800000,101,0,1,11,0.9,40.0,42.00,,
T005,2026-02-17T09:00:16Z,AX-0417,POS,1771318815000,102,0,0,3,25.0,80.0,84.00,,
T006,2026-02-17T09:00:31Z,AX-0417,POS,1771318830000,103,0,1,12,0.8,50.0,254.00,,
T007,2026-02-17T09:00:46Z,AX-0417,POS,1771318845000,104,0,1,12,0.8,4.9,0.00,,
T008,2026-02-17T09:01:00Z,BL-0022,POS,2026-02-17 11:01:00,,,A,10,1.0,15.0,,-90,160
T009,2026-02-17T09:01:01Z,AX-0417,POS,1771318860000,105,0,1,12,0.8,0.0,0.00,,
```

**Exact run command & unedited output:**
```powershell
.\.venv\Scripts\python.exe -m pytest track1_telemetry\bhagawat_karhale_test_telemetry_check.py -q
```
```text
......                                                                   [100%]
6 passed in 1.79s
```

---

### 3.5 Worked Trace: `AX-0417` Median Speed Ratio (`1.050000`)

1. **Input filtering & parsing (`AX-0417` POS):** Load all 35 rows unedited. Filter `device_id == "AX-0417"` and `msg_type == "POS"` (`22` rows). Convert integer string `event_time` (Unix epoch ms) to UTC (`datetime.fromtimestamp(ms / 1000.0, tz=UTC)`).
2. **Windowing (`[2026-02-17T09:00:00Z, 2026-02-17T09:05:00Z)`):** `R001` (`1771318785000` -> `08:59:45Z`) and `R035` (`1771319100000` -> `09:05:00Z`, end-exclusive) are dropped, leaving `20` in-window rows.
3. **De-duplication by earliest `received_utc`:** `09:01:15Z` has two rows (`R011` arrived `09:01:17Z`; `R012` arrived `09:01:22Z`). `R011` is primary; `R012` is excluded (`duplicate_of_R011`).
4. **Validity & unit handling:** `AX-0417` `gnss_speed` is natively in `km/h` (no unit conversion needed) and `can_speed_kmh` is in `km/h`.
   - `R008`: `gnss_speed = 54.1`, `can_speed_kmh = 256.00` (> `64255 / 256 = 250.99609375 km/h` J1939 physical max; corresponds to `65535 / 256 = 255.996 -> 256.00`, `0xFFFF` Not Available) -> excluded (`invalid_can_speed_j1939_out_of_range`).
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
1. **False speeding — `R008` (`AX-0417`):** `can_speed_kmh = 256.00 km/h` (J1939 `0xFFFF` Not Available) instantly flags severe overspeeding on any road.
2. **Possible false speeding.** With a hypothetical 75 km/h limit, R016 CAN at 75.60 km/h triggers the rule while GNSS at 71.7 km/h does not. Both exceed 70 km/h. Neither the actual limit nor the true speed is recorded.
3. **False harsh braking — `R008 -> R010` (`AX-0417`):** Naive consecutive speed drop from `256.00` to `75.60 km/h` in 15 s implies `-12.0 km/h/s` (`-3.34 m/s^2`) phantom emergency braking.
4. **False harsh braking & launch — `R009 -> R013 -> R017` (`BL-0022`):** Void-fix `0.0 m/s` at `R013` creates a `72.0 -> 0.0 -> 72.36 km/h` plunge (`-2.4 km/h/s` over the first `30 s`) and rebound surge inside a `60 s` span while nearby samples suggest about `72 km/h`.
5. **Possible missed braking.** BL falls from 72.36 to 36.36 km/h in 90 s (R017 to R024). AX CAN falls from 18.90 to 0.00 km/h in 30 s (R027 to R029). Both gaps can hide a short hard brake. Neither proves one occurred.
6. **Hidden intra-interval events — `R019 -> R023`:** Any brake-and-recover maneuver inside a `15 s` or `30 s` polling interval is invisible.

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

Under **Section 2(t)** of India's **Digital Personal Data Protection Act, 2023**, *personal data* is any data about an individual identifiable by or in relation to that data. In production vehicles driven by identifiable drivers:
- **Identifiable alone or via shift/vehicle linkage:** `device_id` (maps to vehicle and driver roster), `msg_id`, `event_time`, and `received_utc` (reveal exact shift start/end and break times), plus `gnss_speed` and `can_speed_kmh` (driving patterns, and combined with routes/GPS coordinates in full feeds can re-identify individuals). Diagnostic columns (`fix`, `sats`, `hdop`, `msg_type`, `seq`, `buffered`, `rssi_dbm`, `uptime_s`) identify nobody alone, yet become part of the personal record once linked (`uptime_s` also reveals ignition/shift timing).
- **Minimisation, masking, and aggregation:** Give analysts rotated pseudonymous vehicle tokens (`vehicle_token` with access-controlled identity lookup kept separate), coarsened timestamps, and only task-required columns (dropping raw `rssi_dbm`/`seq`). Give insurers **only** aggregated, window-level safety summaries (`SafeSKOR`, exposure tier, confidence, and consent status), suppressing small cells and stripping raw timestamps, identifiers, and diagnostics so individual trips cannot be reconstructed.

## Verification Note (5 Points)

AI suggested checking the J1939 range instead of filtering only 256.00 km/h. The secondary guide above gives 64255 as the usual two-byte upper bound. Applying the brief’s scale gives 250.99609375 km/h. The next code gives 251.00 km/h, identical after rounding. The new test accepts 250.99 km/h, flags 251.00 km/h as ambiguous and rejects 251.01 km/h. R008 and synthetic T006 remain excluded.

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
