Skand Chaubey
skandchaubey03@gmail.com
https://github.com/Skand03/skand-chaubey/blob/main/Weather%20Network%20Data%20Quality%20Checker.mp4
Run: python checker.py path/to/ridgeline_data_pack

# Ridgeline Schools Weather Network – Data Quality Checker

An automated data-quality assessment tool developed for the **AI Research Engineer Intern** evaluation at **Aeron Systems Pvt. Ltd.**

This software audits multi-station environmental monitoring networks, identifying corrupted records, instrument failures, time-drift anomalies, and maintenance-induced step changes.

---

## 1. Quick Start

### Installation
Ensure Python 3.8+ is installed. Install standard dependencies:
```bash
pip install pandas numpy
```

### Execution
Run the checker using the single required command line invocation, passing the path to the uncompressed data pack directory:
```bash
python checker.py "ridgeline_data_pack (2)"
```

The script processes all 8 stations, evaluates NMEA GPS logs, cross-references volunteer maintenance entries, applies clock corrections to a dedicated evaluation stream, and outputs `flags.csv` into the directory from which it was executed.

---

## 2. Core Detection Architecture

The checker applies a staged verification pipeline designed to avoid spurious cross-gap or chronological artifacts:

| # | Inspection Stage | Target Channels | Detection Logic & Physical Justification |
|---|---|---|---|
| 1 | **GPS Time-Discipline Audit** | `metadata` | Compares logger system timestamps against validated NMEA `$GPRMC` GPS sentences. Detects clock shifts (e.g. logger rebooting to local MDT time) and spatial GPS fix discrepancies. |
| 2 | **Timestamp Integrity & Duplicate Check** | `all`, `timestamp_utc` | Audits raw time series for non-monotonic logging (backward jumps) and repeated timestamps. Distinguishes total rows affected from excess duplicate records. Pre-cleans chronological stream. |
| 3 | **Clock Correction Application** | `timestamp_utc` | Applies validated GPS clock offset (+6.0h for S06 post-reboot) only to a separate evaluation series (`ts_corrected`), preserving original raw timestamps for auditing and preventing double correction. |
| 4 | **Gap Identification** | `all` | Identifies transmission or logger outages exceeding $1.5\times$ the expected sampling interval (>15 min) without generating false spike flags across gaps. |
| 5 | **Physical Plausible Bounds** | `temp_c`, `rh_pct`, `pressure_hpa`, `wind_kmh` | Applies configurable physical plausibility bounds for environmental sensor measurements. Excludes extreme unphysical excursions (e.g., $85^\circ\text{C}$). Detects capacitive RH sensor drift (>100%). |
| 6 | **Isolated Spike Detection** | `temp_c` | Evaluates single-interval pulses ($>15^\circ\text{C}$) strictly bounded by valid 10-minute neighbor readings. Suppresses duplicate flags if already caught by range limits. |
| 7 | **Stuck Sensor Flatline** | `temp_c`, `rh_pct`, `pressure_hpa`, `wind_kmh` | Detects frozen sensor values persisting continuously for $\ge 6.0\text{ hours}$ (calculated as exact elapsed time). Breaks runs at timestamp gaps. Includes terminal check to catch flatlines through file end. |
| 8 | **Deep-Night Screening Window** | `ghi_wm2` | Audits global horizontal irradiance during the deep-night screening window in mean local solar time ($22:00\text{--}04:00$), calculated as $h_{\text{solar}} = \left(h_{\text{UTC}} + \frac{\text{lon}}{15}\right) \bmod 24$ where $h_{\text{UTC}}$ includes fractional hours from minutes and seconds. Evaluates irradiance on the clock-corrected timeline. |
| 9 | **Pressure Step Discontinuities** | `pressure_hpa` | Detects baseline step changes ($\ge 5\text{ hPa}$) caused by uncalibrated board swaps, cross-referencing volunteer notes. Preserves raw observations and flags relative trend adjustment. |
| 10 | **Precipitation Flushing & Obstruction** | `rain_mm` | Distinguishes natural rainfall from artificial water dumps ($>5\text{ mm}/10\text{ min}$) requiring strict 10-minute interval continuity. Flags pre-cleaning periods as obstructed. |
| 11 | **Dynamic Maintenance Qualification** | `wind_kmh`, `temp_c` | Dynamically parses maintenance logs for sensor swaps (e.g., replacement anemometer calibration mismatches) and albedo alterations (fresh white paint near passive shields). |

---

## 3. Repository Structure

```text
├── checker.py          # Standalone, reusable data quality checker script
├── flags.csv           # 18 quality flags generated in reference dataset run
├── report.html         # One-page coordinator summary (printable A4 format)
├── DECISIONS.md        # Technical reasoning, uncertainty analysis, and scaling strategy
├── README.md           # Project documentation and reproduction guide
└── ai_logs/            # AI interaction logs and chat exports
```

---

## 4. Final Generated Quality Flags (`flags.csv`)

The automated pipeline generated **18 quality flags** in the reference dataset run, comprising 12 exclusions, 2 corrections, and 4 retained observations:
- **S01:** Pristine reference station (0 flags).
- **S02:** Pressure step change (+6.5 hPa); absolute calibration remains unverified. Raw data retained; relative trend adjustment qualified.
- **S03:** Electronic temperature spikes ($85^\circ\text{C}$, $-40^\circ\text{C}$) and an 80.0-hour frozen period ($6.5^\circ\text{C}$, 18–21 March, 481 readings).
- **S04:** Clogged rain funnel through 2 April; suspected artificial rainfall flush following funnel cleaning ($33.4\text{ mm}$ across 3 consecutive 10-min readings spanning a 30-min accumulation window); painted fence albedo note.
- **S05:** Sensor drift to $105\%$ during prolonged rain saturation; GPS position discrepancy of $20.5\text{ km}$; source unresolved.
- **S06:** **Critical fault:** GPS-derived clock offset of $-6.0\text{ hours}$ following battery reboot on 24 March. Corrected evaluation timeline uses $+6.0\text{ hours}$ applied strictly to post-reboot records based on file row order; original logger timestamps remain unchanged for traceability. Backward jump of $5.8\text{h}$ and $36$ overlapping timestamp collision records (distinguished from identical duplicate data blocks). After applying the GPS-derived $+6$-hour correction to the evaluation timeline, the previously detected S06 nighttime GHI anomalies are no longer detected. This result is consistent with the clock offset being responsible for the apparent anomalies. Technician dispatch target.
- **S07:** Wind-speed distribution shift following sensor replacement; calibration unverified (mean: 10.9 to 2.5 km/h).
- **S08:** 35.8-hour cellular transmission outage (16–18 March) and backward jump of $167.8\text{h}$ with $144$ excess duplicate records (5 April re-appended at tail).

---

## 5. What Was Not Implemented (Future Roadmap)

1. **Automated Spatial Kriging:** Cross-station spatial interpolation to detect slow sensor calibration drift that stays within physical bounds.
2. **Hypsometric Sea-Level Pressure Reduction:** Barometric reduction of all station pressures to mean sea level (MSL) to validate barometric consistency across elevation gradients ($1437\text{m}$ to $2913\text{m}$).
3. **Automated Transfer Function Synthesis:** Deriving dynamic calibration curve fits for third-party anemometers by co-locating stations during post-processing.
