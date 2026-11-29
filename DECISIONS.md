# DECISIONS.md

## 1. The Visit

**Target Station:** S06 (South Hills Fire Station)  
**Allocation:** One volunteer technician, one-hour visit window next week.

### What the technician does (in priority sequence)
1. **First 15 minutes — Diagnostic Verification:** Connect a serial maintenance console or inspect the logger's LCD screen. Compare the logger's internal system clock against the live UTC readout from the on-board GPS receiver (or a verified cellular/NTP reference). Confirm the 6-hour offset (Mountain Daylight Time, UTC−6, rather than true UTC).
2. **Next 20 minutes — Firmware & GPS Sync Configuration:** Reconfigure the data logger's clock management routine to enable automatic periodic clock discipline from incoming NMEA `$GPRMC` sentences. Force an immediate synchronization cycle. Simulate a power reboot to ensure that upon power cycle the clock does not default back to local standard or daylight time.
3. **Next 15 minutes — Power Supply & Battery Health Audit:** The maintenance log recorded on 2025-03-24: *"Battery was flat after the cloudy week. Swapped battery..."* Test the open-circuit voltage and load voltage of the replacement battery. Clean the solar panel surface, inspect panel orientation, and verify charge controller float voltage to ensure the station will survive the next multi-day overcast event.
4. **Final 10 minutes — End-to-End Broadcast Verification:** Observe at least one full 10-minute logging and transmission cycle. Confirm that the outgoing record timestamp is correctly formatted in UTC.

### Why S06 and not the second-best candidate?
- **Why S06:** At the end of the supplied observation period, S06 had an unresolved six-hour logger clock offset. When the battery died and was replaced on 24 March, the volunteer noted the time "looked right on the screen." The logger rebooted into local Mountain Daylight Time (UTC−6) rather than UTC. NMEA logs prove the GPS receiver maintains valid UTC, but the logger is running 6 hours behind. If the station has not subsequently been serviced, this issue should receive priority because timestamp errors compromise diurnal analysis, solar radiation interpretation, and cross-station comparisons.
- **Why not S03 (Valley Library):** S03 experienced an 80.0-hour temperature freeze at 6.5°C from 18 to 21 March (481 readings), along with four isolated spikes (-40°C and 85°C). However, the sensor spontaneously resumed normal operation on 21 March, and routine volunteer visits on 9 April confirmed the hardware was operating normally. The faults are historical and isolated; they can be handled algorithmically in post-processing.
- **Why not S04 (Foothills Garden):** The clogged rain gauge was already physically unclogged and cleaned by the volunteer on 2 April. The reported 30-minute accumulation window (16:10 to 16:30) represents three consecutive 10-minute rainfall readings (11.0, 11.2, 11.2 mm); the first and last timestamps are 20 minutes apart because timestamps mark interval endpoints. The freshly painted white fence may introduce a slight microclimate radiative warm bias, but evaluating this requires secondary aspirated instrumentation, not an emergency repair visit.

---

## 2. Your Least Certain Call

**The Decision:** Flagging S07's wind speed change (mean dropping from 10.9 km/h to 2.5 km/h after 2025-03-26) with action `keep` rather than `correct` or `exclude`.

### Evidence each way
- **Evidence for a calibration/hardware mismatch:** The volunteer maintenance log explicitly notes on 2025-03-26: *"Old anemometer cups cracked. Fitted the new anemometer from the spares box (different brand, plugs into the same port)."* Different commercial anemometers possess fundamentally different transfer functions (e.g., pulse frequency per unit velocity $v = f \times m + b$, or different internal gear ratios). Plunging an uncalibrated third-party sensor into a logger programmed for a specific pulse constant routinely produces systematic attenuation or scaling errors.
- **Evidence for real meteorological variability:** Spring wind patterns across the Front Range can shift dramatically between turbulent synoptic frontal passages in mid-March and calmer high-pressure stagnation in early April. Directional vane data remained physically active (mean 232° vs 215°), and the new anemometer did not register zero; it continued recording variations up to 14.5 km/h.

### What single piece of information would settle it?
The **specification sheet and calibration constant (pulses per revolution or Hz per m/s)** of the replacement anemometer compared to the original sensor model. If the calibration constant differs, the data can be mathematically corrected by multiplying by the ratio of the two slope constants. Without that hardware specification, applying an arbitrary scaling multiplier would be unscientific. Therefore, the data must be kept as recorded, but qualified with a discontinuity flag.

---

## 3. Where the AI Was Wrong

### Instance 1: Reversing the chronological direction of the S06 clock shift
- **What the AI stated:** When evaluating the nocturnal solar irradiance on S06, an early AI model prompt asserted: *"The logger clock was set to local time initially, and the volunteer's battery swap on 24 March correctly reset the clock to UTC."*
- **How I caught the error:** I directly inspected the raw NMEA `$GPRMC` timestamps in `S06.nmea`. Prior to 24 March 10:10, logger timestamps and GPS UTC matched to the exact second (e.g., logger `2025-03-24 10:00:01` corresponds to GPS `100000.00 UTC`). Immediately following the battery reboot, the logger wrote `2025-03-24 11:00:01` while the GPS receiver reported `170000.00 UTC` — a 6-hour lag ($11 - 17 = -6$). The AI hallucinated a standard narrative ("maintenance fixed the issue") rather than checking the mathematical delta between logger and GPS ground truth.

### Instance 2: Advocating an automatic -6.5 hPa global offset correction for S02
- **What the AI stated:** The AI suggested applying a blanket subtraction of 6.5 hPa to all S02 pressure records after 21 March and marking it "fully calibrated."
- **How I caught the error:** I re-read the volunteer note: *"Swapped the pressure board with the spare from the cupboard... Didnt calibrate, didnt have the kit."* A sudden step discontinuity proves the new sensor's zero-point bias differs from the old sensor's bias, but it does **not** prove the old sensor was accurate and the new one is +6.5 hPa high. Applying a fixed offset restores visual continuity for time-series analysis, but claiming it restores absolute atmospheric pressure is invalid without a calibrated transfer standard. I revised the recommendation to explicitly distinguish relative series continuity from absolute calibration.

---

## 4. Next Year: Unattended Scaling to 500 Stations

If this pipeline must operate unattended across 500 stations without human review of individual flags:

### What to change
1. **Dynamic spatial neighbor cross-validation:** Single-station thresholds fail across varied microclimates. Implement an automated spatial Kriging or nearest-neighbor distance-weighted consensus filter (comparing each station's temperature, pressure, and wind against its 5 closest neighbors adjusted for lapse rate and hypsometric elevation).
2. **Automated GPS-to-Logger Time Rectification:** Run time-audit algorithms as a strict pre-filter. If GPS NMEA proves a systematic time shift, automatically rectify the timestamp stream on a dedicated evaluation series before feeding observations into physics checks, preserving raw observations for auditing.
3. **Automated Station Health Scoring (0–100%):** Instead of emitting thousands of disjoint flag rows, summarize each station's daily performance into an aggregate Data Quality Index (DQI). Automatically triage and rank the bottom 5% of stations for maintenance dispatch.

### What to drop
1. **Unstructured markdown maintenance log parsing:** Regex and keyword matching on volunteer notes cannot scale across 500 stations. Replace markdown notes with structured digital maintenance ticketing (mandatory field drop-downs: "Sensor Model", "Pre-calibrated Y/N", "Serial Number", "Calibration Factor").
2. **Fixed absolute thresholds:** Drop hardcoded physical limits in favor of rolling seasonal climatological percentiles computed from historical reanalysis.

### What I would refuse to automate
- **The automated deletion or overwriting of ambiguous environmental extremes:** I would refuse to automatically "exclude" observations that look anomalous but could represent true high-impact mesoscale meteorological events (e.g., downslope chinook wind gusts, localized microbursts, or severe inversions). Over-automated cleaning creates "sanitized" climate records that erase climate extremes. Such cases must be flagged with `quality_grade = suspect` and routed to an expert triage queue.

---

## 5. By Hand: Solar Noon at S04 on 20 March 2025

### Coordinate Metadata
- Station: S04 (Foothills Community Garden)
- Coordinates: Latitude 39.7540° N, Longitude 105.1460° W

### Hand Calculation
1. **Mean Solar Time Offset:**  
   Earth rotates $360^\circ$ in 24 hours, or $15^\circ$ per hour ($4\text{ minutes per degree}$).  
   Because S04 is west of the Prime Meridian ($0^\circ$), solar noon occurs later than 12:00 UTC:
   $$\Delta t_{\text{longitude}} = \frac{105.1460^\circ}{15^\circ/\text{hour}} = 7.00973\text{ hours} = 7\text{ hours, } 0\text{ minutes, } 35\text{ seconds}$$
   Mean solar noon in UTC:
   $$\text{Mean Solar Noon} = 12:00:00 + 07:00:35 = 19:00:35\text{ UTC}$$

2. **Equation of Time ($\text{EoT}$) on 20 March (Spring Equinox):**  
   Due to Earth's orbital eccentricity and axial tilt ($23.44^\circ$), apparent solar time deviates from mean solar time. On day of year $N = 79$ (20 March):
   $$\text{EoT} \approx -7.5\text{ minutes (apparent sun is slow relative to mean clock)}$$
   $$\text{Apparent Solar Noon (UTC)} = \text{Mean Solar Noon} - \text{EoT} \approx 19:00:35 - (-7\text{ min } 30\text{ s}) \approx 19:08:05\text{ UTC}$$

**Result:** The sun reaches its highest elevation at Station S04 at **approximately 19:08 UTC** on 20 March 2025 (which corresponds to 13:08 MDT local daylight saving time).

### Utility in this Data Quality Context
This physical calculation provides an astronomical benchmark to audit station clocks:
1. **Clock offset verification:** Solar irradiance (`ghi_wm2`) must peak symmetrically around calculated solar noon on clear-sky days.
2. **Nocturnal boundary determination:** Calculating solar zenith angles from coordinates and the equation of time defines the window where nocturnal solar radiation must be physically zero, enabling unambiguous automated detection of clock shifts (such as the 6-hour offset diagnosed on Station S06).
