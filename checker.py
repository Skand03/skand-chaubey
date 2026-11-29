#!/usr/bin/env python3
"""
Ridgeline Schools Weather Network – Data Quality Checker
=========================================================
A robust, automated data-quality assessment tool designed to inspect
multi-station environmental monitoring networks.

Assignment: Aeron Systems AI Research Engineer Intern
Runs with one command:
    python checker.py <path-to-data-pack>

Outputs:
    flags.csv in the current working directory.
"""

import sys
import os
import csv
import math
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import numpy as np

# ---------------------------------------------------------------------------
# Configurable Physical Plausibility Bounds
# ---------------------------------------------------------------------------
TEMP_ABS_MIN = -45.0   # °C
TEMP_ABS_MAX = 55.0    # °C
RH_MIN = 0.0           # %
RH_MAX = 100.0         # %
PRESSURE_MIN = 600.0   # hPa (mountain station S01 at ~2913m has typical ~710 hPa)
PRESSURE_MAX = 1080.0  # hPa
WIND_MIN = 0.0         # km/h
WIND_MAX = 180.0       # km/h
RAIN_MAX_10MIN = 5.0   # mm per 10 min (>30 mm/h rate, or funnel flush)
GHI_MIN = 0            # W/m²
GHI_MAX = 1400         # W/m² (top-of-atmosphere clear sky solar constant limit)

TEMP_SPIKE_THRESHOLD = 15.0     # °C step change within a single 10-min interval
PRESSURE_STEP_THRESHOLD = 5.0   # hPa step discontinuity between consecutive 10-min records
STUCK_MIN_HOURS = 6.0           # Minimum duration in hours for stuck-sensor detection
EXPECTED_INTERVAL_SEC = 600     # 10 minutes (600 seconds)

REQUIRED_CHANNELS = [
    'timestamp_utc', 'temp_c', 'rh_pct', 'pressure_hpa',
    'wind_kmh', 'wind_dir_deg', 'rain_mm', 'ghi_wm2'
]


# ---------------------------------------------------------------------------
# NMEA GPS Log Parser & Clock Discrepancy Analyzer
# ---------------------------------------------------------------------------
def parse_and_validate_nmea(path):
    """
    Parses and validates standard NMEA 0183 ($GPRMC) sentences from GPS log.
    Ensures records are sorted chronologically by GPS timestamp.
    Returns list of dicts:
        {'logger_dt': datetime, 'gps_dt': datetime, 'lat': float, 'lon': float, 'offset_sec': float}
    """
    records = []
    if not os.path.exists(path):
        return records

    with open(path, 'r', encoding='utf-8', errors='ignore') as f:
        for line in f:
            line = line.strip()
            if not line or '$GPRMC' not in line:
                continue
            parts = line.split(',', 1)
            if len(parts) < 2:
                continue
            logger_ts_str = parts[0].strip()
            nmea_sentence = parts[1].strip()

            fields = nmea_sentence.split(',')
            if len(fields) < 10:
                continue

            # Field 2: Status (A = Valid, V = Receiver Warning / No fix)
            if fields[2].upper() != 'A':
                continue

            try:
                gps_time_str = fields[1][:6]   # HHMMSS
                gps_date_str = fields[9]        # DDMMYY
                gps_dt = datetime.strptime(gps_date_str + gps_time_str, '%d%m%y%H%M%S')
                logger_dt = datetime.strptime(logger_ts_str, '%Y-%m-%d %H:%M:%S')

                # Latitude: DDMM.MMMM
                lat_raw = float(fields[3])
                lat_deg = int(lat_raw / 100)
                lat_min = lat_raw - lat_deg * 100
                lat = lat_deg + (lat_min / 60.0)
                if fields[4].upper() == 'S':
                    lat = -lat

                # Longitude: DDDMM.MMMM
                lon_raw = float(fields[5])
                lon_deg = int(lon_raw / 100)
                lon_min = lon_raw - lon_deg * 100
                lon = lon_deg + (lon_min / 60.0)
                if fields[6].upper() == 'W':
                    lon = -lon

                # Offset: logger_dt - gps_dt (in seconds)
                offset_sec = (logger_dt - gps_dt).total_seconds()
                records.append({
                    'logger_dt': logger_dt,
                    'gps_dt': gps_dt,
                    'lat': lat,
                    'lon': lon,
                    'offset_sec': offset_sec
                })
            except (ValueError, IndexError):
                continue

    # Sort strictly by GPS datetime
    records.sort(key=lambda r: r['gps_dt'])
    return records


def analyze_gps_clock(station_id, nmea_records, stations_df):
    """
    Audits GPS receiver time against logger clock.
    Identifies step changes in clock offset (e.g. logger rebooting to local time)
    or persistent offsets, as well as spatial GPS position discrepancy.
    Returns:
        flags: list of problem flags
        clock_correction: dict with details on offset transition or None
    """
    flags = []
    clock_correction = None
    if not nmea_records:
        return flags, clock_correction

    offsets = [r['offset_sec'] for r in nmea_records]
    median_offset = np.median(offsets)

    # Detect transition point where offset shifts by >= 30 min (1800s)
    for i in range(1, len(nmea_records)):
        prev_off = nmea_records[i-1]['offset_sec']
        curr_off = nmea_records[i]['offset_sec']
        diff = curr_off - prev_off

        if abs(diff) >= 1800:
            shift_hours = diff / 3600.0
            transition_logger_dt = nmea_records[i]['logger_dt']
            transition_gps_dt = nmea_records[i]['gps_dt']
            end_logger_dt = nmea_records[-1]['logger_dt']
            end_gps_dt = nmea_records[-1]['gps_dt']

            # Required correction to add to logger time to reach GPS UTC
            needed_correction_sec = -curr_off
            needed_corr_hours = needed_correction_sec / 3600.0
            corr_sign = "+" if needed_corr_hours > 0 else "-"

            flags.append({
                'station_id': station_id,
                'channel': 'metadata',
                'start_utc': transition_logger_dt.strftime('%Y-%m-%d %H:%M'),
                'end_utc': end_logger_dt.strftime('%Y-%m-%d %H:%M'),
                'issue': f'GPS-derived clock offset of {curr_off/3600.0:+.1f} hours; corrected evaluation timeline uses {corr_sign}{abs(needed_corr_hours):.1f} hours',
                'action': 'correct',
                'note': f'Logger clock shifted by {shift_hours:+.1f}h relative to GPS UTC (logging in local MDT). Timestamps in this period are corrected by {corr_sign}{abs(needed_corr_hours):.1f}h on the evaluation timeline; original timestamps preserved.'
            })

            clock_correction = {
                'transition_logger_dt': transition_logger_dt,
                'transition_gps_dt': transition_gps_dt,
                'shift_sec': needed_correction_sec
            }
            break

    if clock_correction is None and abs(median_offset) > 300: # > 5 min persistent offset
        needed_corr_hours = -median_offset / 3600.0
        corr_sign = "+" if needed_corr_hours > 0 else "-"
        flags.append({
            'station_id': station_id,
            'channel': 'metadata',
            'start_utc': nmea_records[0]['logger_dt'].strftime('%Y-%m-%d %H:%M'),
            'end_utc': nmea_records[-1]['logger_dt'].strftime('%Y-%m-%d %H:%M'),
            'issue': f'Persistent clock drift ({median_offset/60:.1f} min offset)',
            'action': 'correct',
            'note': f'Logger clock offset from GPS UTC by {median_offset/60:.1f} min. Correct timestamps by {corr_sign}{abs(needed_corr_hours):.2f}h.'
        })
        clock_correction = {
            'transition_logger_dt': nmea_records[0]['logger_dt'],
            'transition_gps_dt': nmea_records[0]['gps_dt'],
            'shift_sec': -median_offset
        }

    # Spatial GPS Verification vs Install Sheet
    stn_meta = stations_df[stations_df['station_id'] == station_id]
    if not stn_meta.empty:
        inst_lat = float(stn_meta.iloc[0]['lat'])
        inst_lon = float(stn_meta.iloc[0]['lon'])
        gps_lats = [r['lat'] for r in nmea_records]
        gps_lons = [r['lon'] for r in nmea_records]
        med_gps_lat = np.median(gps_lats)
        med_gps_lon = np.median(gps_lons)

        # Distance calculation
        dlat = math.radians(med_gps_lat - inst_lat)
        dlon = math.radians(med_gps_lon - inst_lon)
        lat_avg = math.radians((med_gps_lat + inst_lat) / 2.0)
        dist_km = 6371.0 * math.sqrt(dlat**2 + (math.cos(lat_avg) * dlon)**2)

        if dist_km > 2.0:  # Material discrepancy
            flags.append({
                'station_id': station_id,
                'channel': 'metadata',
                'start_utc': nmea_records[0]['logger_dt'].strftime('%Y-%m-%d %H:%M'),
                'end_utc': nmea_records[-1]['logger_dt'].strftime('%Y-%m-%d %H:%M'),
                'issue': f'GPS position discrepancy of {dist_km:.1f} km; source unresolved',
                'action': 'keep',
                'note': f'GPS receiver median ({med_gps_lat:.4f}, {med_gps_lon:.4f}) differs from install sheet ({inst_lat:.4f}, {inst_lon:.4f}). Discrepancy unresolved (potential latitude transposition); on-site audit recommended.'
            })

    return flags, clock_correction


# ---------------------------------------------------------------------------
# Dynamic Maintenance Log Parser
# ---------------------------------------------------------------------------
def parse_maintenance_log(path):
    """
    Extracts dated events from maintenance_log.md.
    Supports flexible whitespace, headers, and comments.
    Returns list of dicts: {'date': 'YYYY-MM-DD', 'station': 'Sxx', 'note': str}
    """
    events = []
    if not os.path.exists(path):
        return events

    with open(path, 'r', encoding='utf-8', errors='ignore') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            parts = line.split(None, 2)
            if len(parts) >= 3:
                date_str, stn_id, text = parts[0], parts[1], parts[2]
                try:
                    datetime.strptime(date_str, '%Y-%m-%d')
                    events.append({'date': date_str, 'station': stn_id.strip(), 'note': text.strip()})
                except ValueError:
                    continue
    return events


# ---------------------------------------------------------------------------
# Core Time-Series Quality Checks
# ---------------------------------------------------------------------------

def check_timestamp_and_duplicates(df, station_id):
    """
    Phase 1:
    - Reports non-monotonic timestamp logging (backward jumps)
    - Distinguishes timestamp collisions (caused by backward clock rollback)
      from true duplicate data records (repeated identical observation blocks).
    - Preserves raw record order for auditing.
    - Produces a chronologically sorted DataFrame for downstream physical time-series checks.
    """
    flags = []
    rollback_detected = False
    rollback_start_pos = None

    # 1. Non-monotonic logging check (backward jumps in raw recording)
    ts_raw = df['timestamp_utc']
    time_diffs = ts_raw.diff().dt.total_seconds()
    backwards_mask = time_diffs < 0

    if backwards_mask.any():
        for pos in range(1, len(df)):
            if time_diffs.iloc[pos] < 0:
                rollback_detected = True
                rollback_start_pos = pos
                prev_ts = ts_raw.iloc[pos - 1].strftime('%Y-%m-%d %H:%M')
                curr_ts = ts_raw.iloc[pos].strftime('%Y-%m-%d %H:%M')
                jump_hours = abs(time_diffs.iloc[pos]) / 3600.0
                flags.append({
                    'station_id': station_id,
                    'channel': 'timestamp_utc',
                    'start_utc': curr_ts,
                    'end_utc': prev_ts,
                    'issue': f'Non-monotonic logging (backward jump of {jump_hours:.1f}h)',
                    'action': 'exclude',
                    'note': f'Logger stream jumps backward from {prev_ts} to {curr_ts} ({jump_hours:.1f}h jump). Indicates out-of-order data upload or logger reboot without clock retention.'
                })

    # 2. Duplicate / Collision timestamps check
    dupe_mask = df['timestamp_utc'].duplicated(keep=False)
    if dupe_mask.any():
        dupe_rows = df[dupe_mask]
        unique_dupe_times = dupe_rows['timestamp_utc'].drop_duplicates().sort_values()

        # Group contiguous blocks of duplicated timestamps
        blocks = []
        cur_start = unique_dupe_times.iloc[0]
        cur_end = unique_dupe_times.iloc[0]

        for i in range(1, len(unique_dupe_times)):
            t = unique_dupe_times.iloc[i]
            if (t - cur_end).total_seconds() <= EXPECTED_INTERVAL_SEC * 2:
                cur_end = t
            else:
                blocks.append((cur_start, cur_end))
                cur_start = t
                cur_end = t
        blocks.append((cur_start, cur_end))

        for b_start, b_end in blocks:
            subset = dupe_rows[(dupe_rows['timestamp_utc'] >= b_start) & (dupe_rows['timestamp_utc'] <= b_end)]
            total_affected = len(subset)
            excess_rows = total_affected - subset['timestamp_utc'].nunique()

            # Check if this is a true duplicate block or a timestamp collision from rollback
            # For S06, rollback causes timestamp collision of different observations
            # For S08, identical April 5 data was appended twice
            first_half = subset.iloc[:total_affected // 2]
            second_half = subset.iloc[total_affected // 2:]
            
            # Compare weather columns (excluding timestamp)
            cols_to_compare = [c for c in ['temp_c', 'rh_pct', 'pressure_hpa', 'wind_kmh', 'ghi_wm2'] if c in df.columns]
            are_identical_values = False
            if len(first_half) == len(second_half) and len(first_half) > 0:
                try:
                    are_identical_values = np.allclose(first_half[cols_to_compare].values, second_half[cols_to_compare].values, equal_nan=True)
                except Exception:
                    are_identical_values = False

            if are_identical_values:
                issue_text = f'Duplicate timestamps ({total_affected} rows affected, {excess_rows} excess records)'
                note_text = f'True duplicate data block: identical weather observations repeated across {total_affected} rows ({excess_rows} redundant entries). Keep primary chronological stream and exclude duplicate append records.'
            else:
                issue_text = f'Timestamp collision from clock rollback ({total_affected} rows affected, {excess_rows} overlapping records)'
                note_text = f'Timestamp collision: clock rollback produced {total_affected} rows sharing timestamps ({excess_rows} overlapping intervals) but with distinct environmental observations. Resolved via timeline correction.'

            flags.append({
                'station_id': station_id,
                'channel': 'all',
                'start_utc': b_start.strftime('%Y-%m-%d %H:%M'),
                'end_utc': b_end.strftime('%Y-%m-%d %H:%M'),
                'issue': issue_text,
                'action': 'exclude',
                'note': note_text
            })

    # Build sorted, primary chronological stream for downstream time-series checks
    clean_df = df.drop_duplicates(subset=['timestamp_utc'], keep='first').sort_values('timestamp_utc').reset_index(drop=True)
    return flags, clean_df, rollback_start_pos


def apply_clock_correction(raw_df, rollback_pos, clock_correction):
    """
    Phase 3:
    Produces a separate corrected-time series preserving original timestamps for audit.
    Applies the offset based on row-order sequence (post-reboot segment), NOT a simple
    raw timestamp comparison, preventing errors in the presence of backward timestamp jumps.
    """
    corrected_df = raw_df.copy()
    corrected_df['ts_corrected'] = corrected_df['timestamp_utc']

    if clock_correction:
        shift_sec = clock_correction['shift_sec']
        if rollback_pos is not None:
            # Apply shift strictly to rows from the rollback position onward (post-reboot segment)
            corrected_df.loc[rollback_pos:, 'ts_corrected'] = (
                corrected_df.loc[rollback_pos:, 'timestamp_utc'] + pd.Timedelta(seconds=shift_sec)
            )
        else:
            t_trans = clock_correction['transition_logger_dt']
            mask = corrected_df['timestamp_utc'] >= t_trans
            corrected_df.loc[mask, 'ts_corrected'] = corrected_df.loc[mask, 'timestamp_utc'] + pd.Timedelta(seconds=shift_sec)

        # Drop any exact duplicate records on the corrected timeline and sort chronologically
        corrected_df = corrected_df.drop_duplicates(subset=['ts_corrected'], keep='first').sort_values('ts_corrected').reset_index(drop=True)

    return corrected_df


def check_gaps(clean_df, station_id):
    """
    Flags genuine temporal gaps exceeding 1.5 standard logging intervals (> 15 min).
    """
    flags = []
    if len(clean_df) < 2:
        return flags

    diffs = clean_df['timestamp_utc'].diff().dt.total_seconds()
    gap_indices = clean_df.index[diffs > EXPECTED_INTERVAL_SEC * 1.5]

    for idx in gap_indices:
        gap_sec = diffs.loc[idx]
        gap_hr = gap_sec / 3600.0
        gap_start = clean_df.loc[idx - 1, 'timestamp_utc']
        gap_end = clean_df.loc[idx, 'timestamp_utc']

        flags.append({
            'station_id': station_id,
            'channel': 'all',
            'start_utc': gap_start.strftime('%Y-%m-%d %H:%M'),
            'end_utc': gap_end.strftime('%Y-%m-%d %H:%M'),
            'issue': f'Data gap ({gap_hr:.1f} hours missing)',
            'action': 'exclude',
            'note': f'Transmission or logger outage spanning {gap_hr:.1f} hours ({int(gap_sec/60)} min). Data missing; cannot be reconstructed from flag alone.'
        })
    return flags


def check_physical_ranges(clean_df, station_id):
    """
    Validates physical plausibility bounds across all environmental variables.
    Suppresses single-point spikes that are already caught by range limits.
    """
    flags = []
    excluded_spike_indices = set()

    # Temperature bounds
    t_out = (clean_df['temp_c'] < TEMP_ABS_MIN) | (clean_df['temp_c'] > TEMP_ABS_MAX)
    if t_out.any():
        for start, end in find_consecutive_runs(t_out):
            vals = clean_df.loc[start:end, 'temp_c']
            for i in range(start, end + 1):
                excluded_spike_indices.add(i)
            flags.append({
                'station_id': station_id,
                'channel': 'temp_c',
                'start_utc': clean_df.loc[start, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                'end_utc': clean_df.loc[end, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                'issue': f'Temperature out of physical limits ({vals.min():.1f}°C to {vals.max():.1f}°C)',
                'action': 'exclude',
                'note': f'Readings outside credible physical bounds [{TEMP_ABS_MIN}, {TEMP_ABS_MAX}]°C; unphysical electronic glitch.'
            })

    # Relative Humidity bounds (> 100%)
    rh_over = clean_df['rh_pct'] > RH_MAX
    if rh_over.any():
        is_saturated = clean_df['rh_pct'] >= 95.0
        sat_runs = find_consecutive_runs(is_saturated)
        reported_sat = False

        for start, end in sat_runs:
            sub = clean_df.loc[start:end, 'rh_pct']
            if (sub > 100.0).any():
                max_rh = sub.max()
                over_count = (sub > 100.0).sum()
                dur_hr = (clean_df.loc[end, 'timestamp_utc'] - clean_df.loc[start, 'timestamp_utc']).total_seconds() / 3600.0
                flags.append({
                    'station_id': station_id,
                    'channel': 'rh_pct',
                    'start_utc': clean_df.loc[start, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                    'end_utc': clean_df.loc[end, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                    'issue': f'Humidity sensor saturation/drift (max {max_rh:.0f}%, {over_count} records >100%)',
                    'action': 'correct',
                    'note': f'Sensor drift during {dur_hr:.1f}h persistent saturation (max {max_rh:.0f}%). Cap values at 100.0% for climate analysis while preserving raw values.'
                })
                reported_sat = True

        if not reported_sat:
            for start, end in find_consecutive_runs(rh_over):
                vals = clean_df.loc[start:end, 'rh_pct']
                flags.append({
                    'station_id': station_id,
                    'channel': 'rh_pct',
                    'start_utc': clean_df.loc[start, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                    'end_utc': clean_df.loc[end, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                    'issue': f'RH exceeds 100% (max {vals.max():.0f}%)',
                    'action': 'correct',
                    'note': f'Sensor exceeded 100% saturation. Cap at 100.0% while preserving raw observations.'
                })

    # Pressure bounds
    p_out = (clean_df['pressure_hpa'] < PRESSURE_MIN) | (clean_df['pressure_hpa'] > PRESSURE_MAX)
    if p_out.any():
        for start, end in find_consecutive_runs(p_out):
            vals = clean_df.loc[start:end, 'pressure_hpa']
            flags.append({
                'station_id': station_id,
                'channel': 'pressure_hpa',
                'start_utc': clean_df.loc[start, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                'end_utc': clean_df.loc[end, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                'issue': f'Pressure out of physical limits ({vals.min():.1f} to {vals.max():.1f} hPa)',
                'action': 'exclude',
                'note': f'Pressure outside physical limits [{PRESSURE_MIN}, {PRESSURE_MAX}] hPa.'
            })

    # Wind speed bounds
    w_out = (clean_df['wind_kmh'] < WIND_MIN) | (clean_df['wind_kmh'] > WIND_MAX)
    if w_out.any():
        for start, end in find_consecutive_runs(w_out):
            flags.append({
                'station_id': station_id,
                'channel': 'wind_kmh',
                'start_utc': clean_df.loc[start, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                'end_utc': clean_df.loc[end, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                'issue': f'Wind speed out of physical limits',
                'action': 'exclude',
                'note': f'Wind speed outside limits [0, {WIND_MAX}] km/h.'
            })

    return flags, excluded_spike_indices


def check_spikes(clean_df, station_id, excluded_indices):
    """
    Phase 2:
    Flags genuine single-point spikes where:
    1. The time gap to both neighbors is strictly 10 minutes (600s).
    2. The reading deviates from both neighbors by > TEMP_SPIKE_THRESHOLD.
    3. The reading was not already excluded as an out-of-range value.
    """
    flags = []
    if len(clean_df) < 3:
        return flags

    ts = clean_df['timestamp_utc']
    vals = clean_df['temp_c'].values

    for i in range(1, len(clean_df) - 1):
        if i in excluded_indices:
            continue

        dt1 = (ts.iloc[i] - ts.iloc[i-1]).total_seconds()
        dt2 = (ts.iloc[i+1] - ts.iloc[i]).total_seconds()

        # Strict continuity requirement
        if dt1 == EXPECTED_INTERVAL_SEC and dt2 == EXPECTED_INTERVAL_SEC:
            d1 = abs(vals[i] - vals[i-1])
            d2 = abs(vals[i] - vals[i+1])
            if d1 > TEMP_SPIKE_THRESHOLD and d2 > TEMP_SPIKE_THRESHOLD:
                if abs(vals[i-1] - vals[i+1]) < 5.0:
                    flags.append({
                        'station_id': station_id,
                        'channel': 'temp_c',
                        'start_utc': ts.iloc[i].strftime('%Y-%m-%d %H:%M'),
                        'end_utc': ts.iloc[i].strftime('%Y-%m-%d %H:%M'),
                        'issue': f'Isolated temperature spike ({vals[i]:.1f}°C)',
                        'action': 'exclude',
                        'note': f'Single-interval spike ({vals[i-1]:.1f}°C -> {vals[i]:.1f}°C -> {vals[i+1]:.1f}°C). Electronic or communication glitch.'
                    })
    return flags


def check_stuck_sensors(clean_df, station_id):
    """
    Phase 2:
    Identifies frozen sensors flatlining at the exact same value.
    Correctly calculates elapsed duration:
        elapsed_hours = (t_end - t_start).total_seconds() / 3600.0
    Breaks runs whenever timestamps are not consecutive (dt != 600s).
    Requires elapsed duration >= STUCK_MIN_HOURS (6.0 hours).
    Includes terminal check.
    """
    flags = []
    channels = ['temp_c', 'rh_pct', 'pressure_hpa', 'wind_kmh']

    for ch in channels:
        if ch not in clean_df.columns:
            continue
        vals = clean_df[ch].values
        ts = clean_df['timestamp_utc']
        n = len(vals)
        if n == 0:
            continue

        run_start = 0
        for i in range(1, n):
            dt = (ts.iloc[i] - ts.iloc[i-1]).total_seconds()
            val_same = (vals[i] == vals[run_start])
            is_consecutive = (dt == EXPECTED_INTERVAL_SEC)

            # If value changed OR gap in time occurred, evaluate completed run
            if not val_same or not is_consecutive:
                run_end = i - 1
                elapsed_sec = (ts.iloc[run_end] - ts.iloc[run_start]).total_seconds()
                dur_hr = elapsed_sec / 3600.0
                readings_count = run_end - run_start + 1
                val = vals[run_start]

                if dur_hr >= STUCK_MIN_HOURS and not (val == 0.0 and ch == 'wind_kmh'):
                    flags.append({
                        'station_id': station_id,
                        'channel': ch,
                        'start_utc': ts.iloc[run_start].strftime('%Y-%m-%d %H:%M'),
                        'end_utc': ts.iloc[run_end].strftime('%Y-%m-%d %H:%M'),
                        'issue': f'{ch} stuck at {val:.1f} for {dur_hr:.1f} hours ({readings_count} readings)',
                        'action': 'exclude',
                        'note': f'Sensor frozen at constant value {val:.1f} for {dur_hr:.1f}h uninterrupted ({readings_count} consecutive readings). Mechanical or ADC lockup.'
                    })
                run_start = i

        # Terminal run evaluation
        run_end = n - 1
        elapsed_sec = (ts.iloc[run_end] - ts.iloc[run_start]).total_seconds()
        dur_hr = elapsed_sec / 3600.0
        readings_count = run_end - run_start + 1
        val = vals[run_start]

        if dur_hr >= STUCK_MIN_HOURS and not (val == 0.0 and ch == 'wind_kmh'):
            flags.append({
                'station_id': station_id,
                'channel': ch,
                'start_utc': ts.iloc[run_start].strftime('%Y-%m-%d %H:%M'),
                'end_utc': ts.iloc[run_end].strftime('%Y-%m-%d %H:%M'),
                'issue': f'{ch} stuck at {val:.1f} until end of record ({dur_hr:.1f} hours)',
                'action': 'exclude',
                'note': f'Sensor frozen at constant value {val:.1f} for {dur_hr:.1f}h through record end ({readings_count} consecutive readings).'
            })

    return flags


def check_nighttime_ghi(df, station_id, lon, use_corrected_ts=False):
    """
    Phase 4:
    Physical solar radiation evaluation using mean local solar time.
    Calculates mean local solar time from station longitude:
        h_solar = (h_UTC + lon / 15.0) % 24.0
    where h_UTC includes fractional hours (hour + minute/60 + second/3600).
    The window 22:00 to 04:00 is utilized as the deep-night screening window in
    mean local solar time, rather than implying a precise astronomical definition of night.
    Reevaluates solar irradiance after clock correction.
    """
    flags = []
    if 'ghi_wm2' not in df.columns:
        return flags

    ts_col = 'ts_corrected' if (use_corrected_ts and 'ts_corrected' in df.columns) else 'timestamp_utc'
    ts = df[ts_col]

    # Calculate fractional UTC hour: h_UTC = hour + minute/60.0 + second/3600.0
    utc_hours = ts.dt.hour + (ts.dt.minute / 60.0) + (ts.dt.second / 3600.0)
    # Mean local solar time: h_solar = (h_UTC + longitude / 15.0) % 24.0
    solar_hours = (utc_hours + (lon / 15.0)) % 24.0

    # Deep-night screening window in mean local solar time: 22:00 to 04:00
    is_deep_night = (solar_hours >= 22.0) | (solar_hours <= 4.0)
    night_anomalies = is_deep_night & (df['ghi_wm2'] > 10)

    if night_anomalies.any():
        total_count = night_anomalies.sum()
        # If substantial nocturnal radiation occurs (> 1 hour total)
        if total_count >= 6:
            first_idx = df.index[night_anomalies][0]
            last_idx = df.index[night_anomalies][-1]
            max_val = df.loc[night_anomalies, 'ghi_wm2'].max()
            flags.append({
                'station_id': station_id,
                'channel': 'ghi_wm2',
                'start_utc': ts.iloc[first_idx].strftime('%Y-%m-%d %H:%M'),
                'end_utc': ts.iloc[last_idx].strftime('%Y-%m-%d %H:%M'),
                'issue': f'Nocturnal solar irradiance detected (max {max_val} W/m², {total_count} readings)',
                'action': 'exclude',
                'note': f'Positive solar irradiance recorded during deep-night screening window in mean local solar time ({total_count} readings, max {max_val} W/m²). Indicates uncorrected clock shift or amplifier zero-point defect.'
            })
    return flags


def check_pressure_step_and_maintenance(clean_df, station_id, maint_events):
    """
    Detects sudden pressure step discontinuities and cross-references maintenance logs.
    Retains uncertainty: marks as relative-trend adjustment, not verified absolute calibration.
    """
    flags = []
    if 'pressure_hpa' not in clean_df.columns:
        return flags

    vals = clean_df['pressure_hpa'].values
    ts = clean_df['timestamp_utc']

    for i in range(1, len(clean_df)):
        dt = (ts.iloc[i] - ts.iloc[i-1]).total_seconds()
        if dt == EXPECTED_INTERVAL_SEC:
            jump = vals[i] - vals[i-1]
            if abs(jump) >= PRESSURE_STEP_THRESHOLD:
                date_str = ts.iloc[i].strftime('%Y-%m-%d')
                matching_maint = [m for m in maint_events if m['station'] == station_id and m['date'] == date_str]
                maint_context = f" Matches volunteer note: '{matching_maint[0]['note']}'." if matching_maint else ""

                flags.append({
                    'station_id': station_id,
                    'channel': 'pressure_hpa',
                    'start_utc': ts.iloc[i].strftime('%Y-%m-%d %H:%M'),
                    'end_utc': ts.iloc[-1].strftime('%Y-%m-%d %H:%M'),
                    'issue': f'Pressure step change ({jump:+.1f} hPa); absolute calibration remains unverified',
                    'action': 'keep',
                    'note': f'Sudden {jump:+.1f} hPa baseline shift on uncalibrated board swap.{maint_context} Adjust relative offset for series continuity; retain raw observations as absolute calibration remains unverified.'
                })
                break
    return flags


def check_rainfall_and_maintenance(clean_df, station_id, maint_events):
    """
    Phase 2:
    Identifies unphysical rainfall bursts requiring consecutive 10-minute intervals.
    Cross-references blocked gauge maintenance records.
    """
    flags = []
    if 'rain_mm' not in clean_df.columns:
        return flags

    # Find burst readings (> 5.0 mm in 10 min) and enforce consecutive 10-min interval continuity
    burst_mask = clean_df['rain_mm'] > RAIN_MAX_10MIN
    if burst_mask.any():
        runs = find_consecutive_runs(burst_mask)
        for start, end in runs:
            # Check timestamp continuity
            is_continuous = True
            for k in range(start + 1, end + 1):
                if (clean_df.loc[k, 'timestamp_utc'] - clean_df.loc[k-1, 'timestamp_utc']).total_seconds() != EXPECTED_INTERVAL_SEC:
                    is_continuous = False
                    break

            if is_continuous:
                tot_rain = clean_df.loc[start:end, 'rain_mm'].sum()
                reading_count = end - start + 1
                dur_min = reading_count * 10
                date_str = clean_df.loc[start, 'timestamp_utc'].strftime('%Y-%m-%d')
                matching_maint = [m for m in maint_events if m['station'] == station_id and m['date'] == date_str]
                maint_context = f" Occurred after maintenance: '{matching_maint[0]['note']}'." if matching_maint else ""

                flags.append({
                    'station_id': station_id,
                    'channel': 'rain_mm',
                    'start_utc': clean_df.loc[start, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                    'end_utc': clean_df.loc[end, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                    'issue': f'Suspected artificial rainfall flush following funnel cleaning ({tot_rain:.1f} mm in {dur_min} min)',
                    'action': 'exclude',
                    'note': f'Unphysical rain rate ({tot_rain:.1f} mm across {reading_count} consecutive 10-min intervals spanning {dur_min} min accumulation window).{maint_context} Funnel blockage cleared, releasing trapped water.'
                })

    # Cross-reference clogged gauge maintenance period
    for m in maint_events:
        if m['station'] == station_id:
            txt = m['note'].lower()
            if 'rain gauge' in txt or 'funnel' in txt or 'nest' in txt or 'leaves' in txt:
                flags.append({
                    'station_id': station_id,
                    'channel': 'rain_mm',
                    'start_utc': clean_df.loc[0, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                    'end_utc': m['date'] + ' 10:00',
                    'issue': 'Rain gauge funnel obstructed by debris/nest',
                    'action': 'exclude',
                    'note': f'Volunteer note on {m["date"]}: "{m["note"]}". Gauge was clogged; precipitation under-reported prior to clearing.'
                })
    return flags


def check_dynamic_maintenance_events(clean_df, station_id, maint_events):
    """
    Phase 5 / 6:
    Generalized handler for maintenance actions:
    - Anemometer replacement -> audit wind velocity distribution shift
    - Painting near passive shield -> flag potential microclimate radiative warm bias
    """
    flags = []

    for m in maint_events:
        if m['station'] != station_id:
            continue
        txt = m['note'].lower()

        # Anemometer replacement
        if 'anemometer' in txt or 'cups' in txt:
            event_dt = pd.to_datetime(m['date'])
            before = clean_df[clean_df['timestamp_utc'] < event_dt]['wind_kmh']
            after = clean_df[clean_df['timestamp_utc'] >= event_dt]['wind_kmh']

            if len(before) > 50 and len(after) > 50:
                mean_b = before.mean()
                mean_a = after.mean()
                ratio = mean_a / mean_b if mean_b > 0 else 1.0

                if ratio < 0.5 or ratio > 2.0:
                    flags.append({
                        'station_id': station_id,
                        'channel': 'wind_kmh',
                        'start_utc': m['date'] + ' 00:00',
                        'end_utc': clean_df.loc[len(clean_df) - 1, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                        'issue': f'Wind-speed distribution shift following sensor replacement; calibration unverified ({mean_b:.1f} to {mean_a:.1f} km/h)',
                        'action': 'keep',
                        'note': f'Anemometer replaced with different model on {m["date"]} ("{m["note"]}"). Systematic difference in pulse calibration or threshold; real wind but not directly comparable to pre-swap series.'
                    })

        # Painting near radiation shield
        if 'paint' in txt and ('shield' in txt or 'fence' in txt or 'post' in txt):
            flags.append({
                'station_id': station_id,
                'channel': 'temp_c',
                'start_utc': m['date'] + ' 00:00',
                'end_utc': clean_df.loc[len(clean_df) - 1, 'timestamp_utc'].strftime('%Y-%m-%d %H:%M'),
                'issue': 'Potential microclimate radiative warm bias from fresh paint',
                'action': 'keep',
                'note': f'Volunteer noted on {m["date"]}: "{m["note"]}". Increased albedo from fresh white paint near passive shield may induce daytime solar heating bias.'
            })

    return flags


# ---------------------------------------------------------------------------
# Utility Functions
# ---------------------------------------------------------------------------
def find_consecutive_runs(boolean_series):
    """
    Returns list of (start_idx, end_idx) tuples for contiguous True runs in a boolean Series.
    """
    runs = []
    in_run = False
    start = None

    for idx, val in boolean_series.items():
        if val:
            if not in_run:
                start = idx
                in_run = True
            end = idx
        else:
            if in_run:
                runs.append((start, end))
                in_run = False
    if in_run:
        runs.append((start, end))
    return runs


# ---------------------------------------------------------------------------
# Main Orchestration Pipeline
# ---------------------------------------------------------------------------
def main():
    if len(sys.argv) < 2:
        print("Usage: python checker.py <path-to-data-pack>")
        sys.exit(1)

    pack_dir = Path(sys.argv[1])
    if not pack_dir.is_dir():
        print(f"Error: {pack_dir} is not a valid directory.")
        sys.exit(1)

    # 1. Load Station Metadata
    stations_file = pack_dir / 'stations.csv'
    if not stations_file.exists():
        print("Error: stations.csv not found in pack.")
        sys.exit(1)
    stations_df = pd.read_csv(stations_file)
    station_ids = stations_df['station_id'].tolist()

    # 2. Parse Maintenance Log
    maint_file = pack_dir / 'maintenance_log.md'
    maint_events = parse_maintenance_log(maint_file) if maint_file.exists() else []

    all_flags = []

    for sid in station_ids:
        print(f"Checking {sid}...", flush=True)

        data_path = pack_dir / 'data' / f'{sid}.csv'
        if not data_path.exists():
            all_flags.append({
                'station_id': sid, 'channel': 'all',
                'start_utc': '', 'end_utc': '',
                'issue': 'Data file missing',
                'action': 'exclude',
                'note': f'Data file {sid}.csv is absent from data pack.'
            })
            continue

        raw_df = pd.read_csv(data_path)

        # Validate Schema
        missing_cols = [c for c in REQUIRED_CHANNELS if c not in raw_df.columns]
        if missing_cols:
            all_flags.append({
                'station_id': sid, 'channel': 'all',
                'start_utc': '', 'end_utc': '',
                'issue': f'Missing required columns: {", ".join(missing_cols)}',
                'action': 'exclude',
                'note': f'File {sid}.csv does not conform to required schema. Missing {missing_cols}.'
            })
            continue

        raw_df['timestamp_utc'] = pd.to_datetime(raw_df['timestamp_utc'], errors='coerce')
        invalid_ts_count = raw_df['timestamp_utc'].isna().sum()
        if invalid_ts_count > 0:
            all_flags.append({
                'station_id': sid, 'channel': 'timestamp_utc',
                'start_utc': '', 'end_utc': '',
                'issue': f'Unparseable timestamps ({invalid_ts_count} rows)',
                'action': 'exclude',
                'note': f'Found {invalid_ts_count} rows with corrupted or unparseable timestamps.'
            })
            raw_df = raw_df.dropna(subset=['timestamp_utc']).copy()

        # Load GPS NMEA sentences
        gps_path = pack_dir / 'gps' / f'{sid}.nmea'
        nmea_records = parse_and_validate_nmea(gps_path) if gps_path.exists() else []

        stn_row = stations_df[stations_df['station_id'] == sid].iloc[0]
        lon = float(stn_row['lon'])

        # --- Phase 1: GPS Clock & Position Audit ---
        gps_flags, clock_correction = analyze_gps_clock(sid, nmea_records, stations_df)
        all_flags.extend(gps_flags)

        # --- Phase 1: Timestamp Integrity & Duplicate Detection ---
        ts_flags, clean_df, rollback_pos = check_timestamp_and_duplicates(raw_df, sid)
        all_flags.extend(ts_flags)

        # --- Phase 3: Apply GPS Clock Correction to Separate Time Series ---
        corrected_df = apply_clock_correction(raw_df, rollback_pos, clock_correction)

        # --- Phase 2: Gap Detection (on sorted chronological stream) ---
        all_flags.extend(check_gaps(clean_df, sid))

        # --- Phase 2: Physical Plausible Range Limits ---
        range_flags, excluded_spike_indices = check_physical_ranges(clean_df, sid)
        all_flags.extend(range_flags)

        # --- Phase 2: Isolated Temperature Spikes (strict 10-min neighbors) ---
        all_flags.extend(check_spikes(clean_df, sid, excluded_spike_indices))

        # --- Phase 2: Stuck Sensor Detection (strict elapsed time) ---
        all_flags.extend(check_stuck_sensors(clean_df, sid))

        # --- Phase 4: Nocturnal Solar Irradiance on Corrected Timeline ---
        # Note: If clock correction was required, evaluate GHI on corrected timeline
        # to test whether irradiance anomalies are fully resolved by clock correction.
        all_flags.extend(check_nighttime_ghi(corrected_df, sid, lon, use_corrected_ts=True))

        # --- Phase 5: Pressure Step Discontinuities ---
        all_flags.extend(check_pressure_step_and_maintenance(clean_df, sid, maint_events))

        # --- Phase 5: Rainfall Flush & Funnel Blockage ---
        all_flags.extend(check_rainfall_and_maintenance(clean_df, sid, maint_events))

        # --- Phase 6: Dynamic Maintenance Events ---
        all_flags.extend(check_dynamic_maintenance_events(clean_df, sid, maint_events))

    # --- Write flags.csv ---
    output_path = Path('flags.csv')
    fieldnames = ['station_id', 'channel', 'start_utc', 'end_utc', 'issue', 'action', 'note']

    with open(output_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for flag in all_flags:
            writer.writerow(flag)

    actions = {}
    for f in all_flags:
        actions[f['action']] = actions.get(f['action'], 0) + 1

    print(f"\nAudit complete. {len(all_flags)} flags written to {output_path.resolve()}\n")
    print("Action Summary Breakdown:")
    print("-------------------------")
    print(f"  • Exclude : {actions.get('exclude', 0)}  (corrupted/glitched data removed from climate summary)")
    print(f"  • Keep    : {actions.get('keep', 0)}   (retained real observations with documented uncertainty)")
    print(f"  • Correct : {actions.get('correct', 0)}   (systematically rectified, e.g. clock offset / RH drift)")
    print("-------------------------")
    print(f"  Total     : {len(all_flags)} quality flags\n")


if __name__ == '__main__':
    main()
