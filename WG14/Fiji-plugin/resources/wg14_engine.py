#!/usr/bin/env python3
"""
WG14 room-temperature protocol — sliding-window DeltaT analysis.

Implements the WG14 publication formula:

    DeltaT_max(tau) =      max          (   max        T(t)  -     min        T(t) )
                     t_m in [0, t_end-tau]  t in [t_m, t_m+tau]      t in [t_m, t_m+tau]

  - slide a window of duration tau sample-by-sample across the record
  - for each window position: DeltaT = max(T) - min(T) inside the window
  - report the MAXIMUM DeltaT across all window positions
  - do this for tau = 1 h and 24 h (12 h optional, some vendor specs use it)

Default: fixed elapsed-time windows, closed at both ends, evaluated at observed
end timestamps. Only full-duration windows inside the recorded span are eligible.

Compliance (AIM 2): vendor room specs give a tolerance PER timescale, so limits
are per window: --limits 1h=1.0 24h=2.0 tests DeltaT_max <= limit for each
window that has one. Windows without a limit fall back to the tentative AIM 3
mean flag (mean DeltaT > 1.5 C "problematic"; SD threshold still undefined).

Time mode rejects windows with insufficient readings or excessive internal or
boundary gaps. Defaults (95% expected readings, max gap 3 inferred sample steps)
are provisional validation settings, not WG14-approved thresholds. No interpolation.

Input formats, all auto-detected:
  - ELV logger export  : Time,Temperature(C),Humidity(%),Dewpoint(C),HeatIndex(C)
                         one file = one sensor, named after the file stem
  - wide               : timestamp + one column per sensor
  - long / tidy        : timestamp, sensor_id, ..., temperature_C

In the Freiburg dataset one channel is one ROOM (CH1..CH8) and one file is one
room-year. Several files loaded together are therefore compared side by side, but
the AIM 3 inter-sensor spread stays off unless --same-room says they are co-located.

Outputs per group:
  <stem>_dT_summary.csv  — per (sensor, window): DeltaT max/p95/p99/mean/median,
                           time of the maximum, limit + compliance + % windows over,
                           window counts, and per-sensor coverage (span, %, largest gap)
  <stem>_dT_plot.png     — raw temperatures (auto min–max envelope on long records),
                           one DeltaT panel per window with its limit line,
                           optional humidity panel (--with-humidity),
                           zoom on the worst event, and a month x hour heatmap of
                           the shortest-window DeltaT on records >= 60 days
Batch / by-room runs additionally write all_*_dT_summary.csv and an overview bar
chart (all_*_dT_overview.png) comparing every room against the limits.

Usage:
    python3 wg14_sliding_window_V2.py 2019CH1A.CSV
    python3 wg14_sliding_window_V2.py 2019CH*.CSV                 # 8 rooms, compared
    python3 wg14_sliding_window_V2.py roomA_*.CSV --same-room     # AIM 3 spread
    python3 wg14_sliding_window_V2.py data.csv --windows 1h 12h 24h \
            --limits 1h=1.0 12h=1.5 24h=2.0 --with-humidity
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
from pathlib import Path

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


TIME_CANDIDATES = ("timestamp", "time", "datetime", "date_time", "date")
TEMPERATURE_CANDIDATES = ("temperature", "temp", "t_c")
# Columns an environmental logger writes alongside temperature. Never sensors.
COMPANION_CANDIDATES = ("humidity", "dewpoint", "heatindex", "pressure", "co2")


def _norm(name: object) -> str:
    """Normalise a column name for loose matching."""
    return str(name).strip().lower().replace(" ", "").replace("_", "").replace("-", "")


def _matches(name: object, candidates: tuple[str, ...]) -> bool:
    n = _norm(name)
    return any(c.replace("_", "") in n for c in candidates)


# ----------------------------------------------------------------------
# Loading
# ----------------------------------------------------------------------
def read_csv_tolerant(path: str | Path) -> pd.DataFrame:
    """Read a CSV, tolerating NUL padding written by a failing logger / SD card.

    17 of the 61 Freiburg exports contain a contiguous block of NUL bytes where
    records were lost. The surviving records parse normally once the NULs are
    stripped; the lost ones are simply absent and show up as a time gap.

    Removing the NULs splices the truncated record before the block onto the first
    record after it, leaving one malformed line per corrupted block. That line is
    dropped and reported — it is a genuinely unrecoverable reading, not a parser
    quirk to be papered over silently.
    """
    path = Path(path)
    raw = path.read_bytes()
    if b"\x00" not in raw:
        return pd.read_csv(io.BytesIO(raw))

    raw = raw.replace(b"\x00", b"")
    try:
        return pd.read_csv(io.BytesIO(raw))
    except pd.errors.ParserError:
        df = pd.read_csv(io.BytesIO(raw), on_bad_lines="skip")
        data_lines = raw.count(b"\n") - 1  # minus the header
        dropped = data_lines - len(df)
        print(f"  ! {path.name}: NUL-corrupted block; dropped {dropped} malformed "
              f"line(s) at the corruption boundary ({len(df):,} readings kept).")
        return df


def _find_time_col(df: pd.DataFrame, time_col: str) -> str | None:
    by_norm = {_norm(c): c for c in df.columns}
    return by_norm.get(_norm(time_col)) or next(
        (c for c in df.columns if _matches(c, TIME_CANDIDATES)), None
    )


def load_one(path: str | Path, time_col: str = "timestamp") -> pd.DataFrame:
    """Load one file into a time-indexed wide frame (one column per sensor)."""
    path = Path(path)
    df = read_csv_tolerant(path)
    by_norm = {_norm(c): c for c in df.columns}

    # --- long / tidy format -> pivot to wide ---
    if "sensorid" in by_norm and any(_matches(c, ("temperaturec", "temperature")) for c in df.columns):
        tcol = _find_time_col(df, time_col)
        if tcol is None:
            raise ValueError(f"{path.name}: no time column found. Columns: {list(df.columns)}")
        value_col = next(c for c in df.columns if _matches(c, TEMPERATURE_CANDIDATES))
        df[tcol] = pd.to_datetime(df[tcol], errors="coerce")
        df = df.dropna(subset=[tcol])
        wide = df.pivot_table(index=tcol, columns=by_norm["sensorid"], values=value_col)
        wide.index.name = "timestamp"
        return wide.sort_index()

    # --- locate the time column ---
    tcol = _find_time_col(df, time_col)
    if tcol is None:
        raise ValueError(f"{path.name}: no time column found. Columns: {list(df.columns)}")

    df[tcol] = pd.to_datetime(df[tcol], errors="coerce")
    df = df.dropna(subset=[tcol]).set_index(tcol).sort_index()
    df.index.name = "timestamp"

    # DST fall-back (and logger hiccups) duplicate timestamps — a handful per
    # room per year. Left in, they crash the side-by-side concat downstream
    # (pandas cannot reindex a duplicated axis), so dedup at the source.
    dup = df.index.duplicated(keep="first")
    if dup.any():
        df = df[~dup]

    temp_cols = [c for c in df.columns if _matches(c, TEMPERATURE_CANDIDATES)]
    companions = [c for c in df.columns if _matches(c, COMPANION_CANDIDATES)]

    if len(temp_cols) == 1:
        # Single-sensor logger export: the file is the sensor. Name it after the
        # file so several channels can be loaded side by side.
        series = pd.to_numeric(df[temp_cols[0]], errors="coerce")
        return series.rename(path.stem).to_frame()

    # --- generic wide: every non-companion column is a sensor ---
    sensors = [c for c in df.columns if c not in companions]
    out = df[sensors].apply(pd.to_numeric, errors="coerce")
    out = out.loc[:, out.notna().any()]
    if out.empty:
        raise ValueError(f"{path.name}: no numeric sensor columns found.")
    return out


def load_wide(paths: list[str] | str, time_col: str = "timestamp") -> pd.DataFrame:
    """Load one or many files and outer-join them on the time index.

    Channels are NOT resampled onto a shared grid here: each sensor keeps its own
    timestamps, because the Freiburg channels only share ~500 of ~94 000 stamps.
    `analyse()` works per sensor on that sensor's own timeline.
    """
    if isinstance(paths, (str, Path)):
        paths = [paths]

    frames = []
    sources = {}
    for p in paths:
        frame = load_one(p, time_col=time_col)
        for col in frame.columns:
            name, k = str(col), 2
            while name in {c for f in frames for c in f.columns}:
                name, k = f"{col}_{k}", k + 1
            if name != str(col):
                frame = frame.rename(columns={col: name})
            sources[name] = [str(Path(p).resolve())]
        frames.append(frame)

    df = pd.concat(frames, axis=1).sort_index()
    df = df[~df.index.duplicated(keep="first")]
    if df.empty:
        raise ValueError("No data loaded.")
    df.attrs["sensor_sources"] = sources
    return df


def load_merged(paths: list[str] | list[Path], name: str,
                time_col: str = "timestamp") -> pd.DataFrame:
    """Concatenate several files of the SAME room into one continuous series.

    Used to join a room's yearly exports (2019CH1A .. 2026CH1A) into a single
    record. The files are stacked in time, not side by side; the year boundaries
    become ordinary gaps that the gap guard in `analyse()` handles.
    """
    series = []
    for p in paths:
        frame = load_one(p, time_col=time_col)
        if frame.shape[1] != 1:
            raise ValueError(
                f"{Path(p).name} holds {frame.shape[1]} sensors; merging is only "
                f"defined for single-sensor files."
            )
        series.append(frame.iloc[:, 0])

    merged = pd.concat(series).sort_index()
    # Overlapping exports would otherwise double-count a reading.
    merged = merged[~merged.index.duplicated(keep="first")]
    result = merged.rename(name).to_frame()
    result.attrs["sensor_sources"] = {str(name): [str(Path(p).resolve()) for p in paths]}
    return result


def load_humidity(paths: list[str] | list[Path], merge_as: str | None = None,
                  time_col: str = "timestamp") -> pd.DataFrame | None:
    """Relative-humidity companion series from logger files, for the plot only.

    The ELV station logs humidity alongside temperature; it never enters the
    DeltaT analysis (the protocol is about temperature) but a panel of it is
    cheap context. Returns None when no input carries a humidity column.
    """
    frames: list[pd.Series] = []
    for p in map(Path, paths):
        try:
            df = read_csv_tolerant(p)
        except Exception:
            continue
        tcol = _find_time_col(df, time_col)
        hcol = next((c for c in df.columns if "humidity" in _norm(c)), None)
        if tcol is None or hcol is None:
            continue
        stamps = pd.to_datetime(df[tcol], errors="coerce")
        series = pd.to_numeric(df[hcol], errors="coerce")
        series.index = stamps
        series = series[series.index.notna()].sort_index()
        series = series[~series.index.duplicated(keep="first")]
        if series.notna().any():
            frames.append(series.rename(merge_as or p.stem))

    if not frames:
        return None
    if merge_as:
        out = pd.concat(frames).sort_index()
        out = out[~out.index.duplicated(keep="first")].to_frame()
    else:
        out = pd.concat(frames, axis=1).sort_index()
    return out


# The ELV logger reports the endpoints of its measuring range when the probe is
# faulty or disconnected. Left in, a single such reading turns into a 100 K DeltaT
# (60 - -40) and dominates the maximum for a whole room.
FAULT_VALUES = (-40.0, 60.0)


def clean_readings(
    df: pd.DataFrame,
    keep_faults: bool = False,
    valid_range: tuple[float, float] | None = None,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Blank out sensor-fault codes and out-of-range readings. Returns (df, counts)."""
    out = df.copy()
    dropped: dict[str, int] = {}

    for col in out.columns:
        series = out[col]
        bad = pd.Series(False, index=series.index)
        if not keep_faults:
            bad |= series.isin(FAULT_VALUES)
        if valid_range is not None:
            lo, hi = valid_range
            bad |= series.notna() & ((series < lo) | (series > hi))
        n = int(bad.sum())
        if n:
            out[col] = series.mask(bad)
            dropped[str(col)] = n

    return out, dropped


def infer_step(index: pd.DatetimeIndex) -> pd.Timedelta:
    """Median sampling interval — never hard-code 1 min."""
    step = index.to_series().diff().median()
    if pd.isna(step) or step <= pd.Timedelta(0):
        raise ValueError("Could not infer a positive sampling interval from timestamps.")
    return step


def sensor_quality(series: pd.Series, step: pd.Timedelta) -> dict:
    """Coverage of one sensor's record: span, % of expected readings, largest hole.

    With 61 room-year files the first question is which records are usable at
    all; these columns make that triage possible from the summary alone.
    """
    span = series.index[-1] - series.index[0]
    expected = int(span / step) + 1
    gaps = series.index.to_series().diff().dropna()
    return {
        "span_start": series.index[0],
        "span_end": series.index[-1],
        "coverage_pct": round(100.0 * len(series) / expected, 1) if expected > 0 else np.nan,
        "largest_gap": gaps.max() if len(gaps) else pd.Timedelta(0),
    }


# ----------------------------------------------------------------------
# Core sliding-window DeltaT
# ----------------------------------------------------------------------
def time_window_delta_t(series, width, step, min_coverage=0.95, max_gap_factor=3.0, rejected_callback=None):
    """Trailing closed windows [end-width,end], ending at observed timestamps.

    Return masked delta and candidate/gap/coverage counts. Rejection reasons
    may overlap; only total invalid counts are unique. No extrapolation.
    """
    times = series.index.as_unit('ns').asi8
    end = np.arange(len(series))
    starts = times - width.value
    left = np.searchsorted(times, starts, side='left')
    expected = int(width // step) + 1
    count = end - left + 1
    complete_span = starts >= times[0]
    allowed_gap = step.value * max_gap_factor
    # Count excessive internal gaps, excluding the gap before the first reading.
    bad = np.r_[0, np.cumsum(np.diff(times) > allowed_gap)]
    gap_bad = ((bad[end] - bad[left]) > 0) | (times[left] - starts > allowed_gap)
    coverage_bad = (count < 2) | (count < min_coverage * expected)
    valid = complete_span & ~gap_bad & ~coverage_bad
    if rejected_callback is not None:
        reject = complete_span & ~valid
        if reject.any():
            rejected_callback(pd.DataFrame({
                "window_start": series.index[reject] - width,
                "window_end": series.index[reject],
                "observed_readings": count[reject],
                "expected_readings": expected,
                "coverage_pct": 100.0 * count[reject] / expected,
                "insufficient_coverage": coverage_bad[reject],
                "excessive_gap": gap_bad[reject],
            }))
    rolling = series.rolling(width, closed='both', min_periods=2)
    delta = (rolling.max() - rolling.min()).where(valid)
    return delta, int(complete_span.sum()), int((complete_span & gap_bad).sum()), int((complete_span & coverage_bad).sum())


def severity_counts(valid, limit, warning_fraction=0.8):
    """Descriptive screening relative to an explicitly supplied limit, not a standard."""
    if len(valid) == 0:
        return "Not assessable", None, None, None
    if limit is None:
        return "No limit supplied", None, None, None
    # Match the existing compliance comparison; classify before rounding.
    high = int((valid > limit).sum())
    medium = int(((valid > warning_fraction * limit) & (valid <= limit)).sum())
    ok = len(valid) - high - medium
    return ("High" if high else "Medium" if medium else "OK"), ok, medium, high


def analyse(
    df: pd.DataFrame,
    windows: list[str],
    mean_flag: float,
    limits: dict[str, float] | None = None,
    min_coverage: float = 0.95,
    max_gap_factor: float = 3.0,
    rejected_callback=None,
    warning_fraction: float = 0.8,
) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """Run the sliding-window analysis for each sensor and window width.

    Time mode uses fixed elapsed durations and separate completeness/gap checks.

    Compliance semantics: a per-window limit (AIM 2 — vendor tolerances are per
    timescale) is tested against DeltaT_max. The single mean flag stays as the
    tentative AIM 3 descriptor; the two answer different questions, so both are
    reported. Percentiles and the % of windows over the limit are included
    because DeltaT_max alone is dominated by the single worst event of the
    record; p95/p99 separate a chronically unstable room from one door-open.

    Returns:
        summary : one row per (sensor, window) with statistics, compliance,
                  and per-sensor coverage
        traces  : {window_label: DataFrame of per-window DeltaT time series per sensor}
    """
    if not np.isfinite(min_coverage) or not 0 < min_coverage <= 1:
        raise ValueError('min_coverage must be in (0, 1]')
    if not np.isfinite(max_gap_factor) or max_gap_factor < 1:
        raise ValueError('max_gap_factor must be finite and >= 1')
    if not np.isfinite(warning_fraction) or not 0 < warning_fraction < 1:
        raise ValueError('warning_fraction must be between 0 and 1 (exclusive)')
    limits = limits or {}
    rows = []
    traces: dict[str, pd.DataFrame] = {}
    quality: dict[str, dict] = {}

    for w_label in windows:
        w = pd.Timedelta(w_label)
        limit = limits.get(w_label)
        per_sensor = {}

        for sensor in df.columns:
            # Each sensor is analysed on its own timeline; a joined frame is mostly
            # NaN when channels do not share timestamps.
            series = df[sensor].dropna()
            if len(series) < 2:
                print(f"  ! {sensor}: fewer than 2 readings; skipping.")
                continue

            step = infer_step(series.index)
            if sensor not in quality:
                quality[sensor] = sensor_quality(series, step)

            n = int(w // step) + 1
            if n < 2:
                print(f"  ! {sensor} @ {w_label}: window smaller than sampling step; skipping.")
                continue
            dT, candidates, dropped, coverage_dropped = time_window_delta_t(
                series, w, step, min_coverage, max_gap_factor,
                (lambda rows: rejected_callback(sensor, w_label, rows)) if rejected_callback else None)

            per_sensor[sensor] = dT
            valid = dT.dropna()
            has = len(valid) > 0
            severity, n_ok, n_medium, n_high = severity_counts(valid, limit, warning_fraction)
            rows.append({
                "sensor": sensor,
                "window": w_label,
                "n_samples": n,
                "dT_max_C": round(float(valid.max()), 2) if has else np.nan,
                "dT_max_time": valid.idxmax() if has else pd.NaT,
                "dT_p95_C": round(float(valid.quantile(0.95)), 2) if has else np.nan,
                "dT_p99_C": round(float(valid.quantile(0.99)), 2) if has else np.nan,
                "dT_mean_C": round(float(valid.mean()), 2) if has else np.nan,
                "dT_median_C": round(float(valid.median()), 2) if has else np.nan,
                "n_windows": int(len(valid)),
                "n_windows_dropped_gap": dropped,
                "window_mode": "fixed_elapsed_time",
                "sampling_step": step,
                "n_windows_candidates": candidates,
                "n_windows_invalid": candidates - len(valid),
                "pct_windows_invalid": round(100 * (candidates - len(valid)) / candidates, 2) if candidates else np.nan,
                "n_windows_dropped_coverage": coverage_dropped,
                "min_coverage": min_coverage,
                "max_gap_factor": max_gap_factor,
                "maximum_allowed_gap": step * max_gap_factor,
                "limit_C": limit,
                "severity": severity,
                "warning_fraction": warning_fraction,
                "warning_level_C": warning_fraction * limit if limit is not None else np.nan,
                "n_windows_ok": n_ok,
                "n_windows_medium": n_medium,
                "n_windows_high": n_high,
                "pct_windows_gt_limit": (round(100.0 * float((valid > limit).mean()), 2)
                                         if has and limit is not None else np.nan),
                "compliant": (bool(valid.max() <= limit)
                              if has and limit is not None else None),
                "assessment_scope": "valid windows only" if has else "not assessable",
                "flag_mean_gt_thr": bool(valid.mean() > mean_flag) if has else False,
                **quality[sensor],
            })

        if per_sensor:
            traces[w_label] = pd.DataFrame(per_sensor).sort_index()

    return pd.DataFrame(rows), traces


def inter_sensor_spread(df: pd.DataFrame, step: pd.Timedelta | None = None) -> pd.Series:
    """Instantaneous spread across sensors (max - min at each timestamp).

    Meeting decision: inter-sensor comparison belongs to AIM 3 (>=3 sensors).

    ONLY meaningful for sensors in the SAME room. In the Freiburg dataset one
    channel is one room, so running this across CH1..CH8 would measure the
    difference between rooms, not the uniformity within one. Hence --same-room
    must be given explicitly; see main().

    Channels rarely share exact timestamps, so readings are first binned onto a
    common grid (the median sampling step). Only bins holding at least two
    sensors contribute — otherwise the "spread" would be one sensor against itself.
    """
    if df.shape[1] < 2:
        return pd.Series(dtype=float)

    if step is None:
        step = infer_step(df.index)
    binned = df.resample(step).mean()
    enough = binned.notna().sum(axis=1) >= 2
    spread = (binned.max(axis=1) - binned.min(axis=1))[enough]
    return spread.dropna()


# ----------------------------------------------------------------------
# Plot
# ----------------------------------------------------------------------
def plot_bin(index: pd.DatetimeIndex, max_points: int = 3000) -> pd.Timedelta | None:
    """Bin width for plotting, or None when the record is small enough to draw raw.

    A merged multi-year room is millions of points; matplotlib draws them slowly
    and the result is unreadable ink. Above `max_points` the panels switch to a
    binned representation: min–max envelope for temperatures, bin-max for DeltaT
    (max preserves the worst case — the quantity the protocol reports).
    """
    if len(index) <= max_points:
        return None
    span = index[-1] - index[0]
    return max(span / max_points, pd.Timedelta("1min"))


def worst_event(traces: dict[str, pd.DataFrame]) -> tuple[str, str, pd.Timestamp, float] | None:
    """(window, sensor, end time, value) of the largest DeltaT in the shortest window.

    The shortest window is the diagnostic one: its maximum is a localisable event
    (door, AC dropout, artefact), while a 24 h maximum is spread over a whole day.
    """
    if not traces:
        return None
    w_label = min(traces, key=lambda k: pd.Timedelta(k))
    stacked = traces[w_label].stack()
    if stacked.empty:
        return None
    t, sensor = stacked.idxmax()
    return w_label, str(sensor), t, float(stacked.max())


def heatmap_table(traces: dict[str, pd.DataFrame]) -> tuple[str, pd.DataFrame] | None:
    """Month x hour-of-day table of median short-window DeltaT, for long records.

    Only built when the record spans >= 60 days and a window of <= 2 h exists:
    shorter records have no seasonal story to tell, and a 24 h window has no
    hour-of-day resolution. On the Freiburg multi-year rooms this panel is where
    seasonal HVAC behaviour becomes visible — the AIM 3 narrative.
    """
    if not traces:
        return None
    w_label = min(traces, key=lambda k: pd.Timedelta(k))
    if pd.Timedelta(w_label) > pd.Timedelta("2h"):
        return None
    combined = traces[w_label].median(axis=1).dropna()
    if combined.empty or combined.index[-1] - combined.index[0] < pd.Timedelta(days=60):
        return None
    tbl = (combined.groupby([combined.index.month, combined.index.hour])
           .median().unstack(level=0))
    tbl = tbl.reindex(index=range(24), columns=range(1, 13))
    # 0.1 C logger resolution: anything past 2 decimals is float noise, and on a
    # near-constant table that noise would otherwise become the whole colour range.
    return w_label, tbl.round(2)


def _draw_series(ax, series: pd.Series, binned: bool, **kw) -> None:
    """Plot a time series without bridging data holes with a straight line.

    Binned series sit on a common grid where empty bins are NaN, which breaks
    the line naturally. Unbinned series must be dropna'd first (side-by-side
    sensors interleave NaN at each other's stamps), so holes are re-broken by
    blanking the first point after any jump > 5x the median step — one point
    of ink traded against a line drawn across a months-long gap.
    """
    if binned:
        ax.plot(series.index, series.values, **kw)
        return
    seg = series.dropna()
    if len(seg) > 2:
        diff = seg.index.to_series().diff()
        step = diff.median()
        if pd.notna(step) and step > pd.Timedelta(0):
            seg = seg.mask((diff > 5 * step).values)
    ax.plot(seg.index, seg.values, **kw)


def measurement_label(sensor, meta, short_id=False):
    """Human-readable sensor and physical location; original IDs stay in CSVs."""
    name = str(sensor)
    if short_id:
        match = re.fullmatch(r"(?:19|20)\d{2}[_ -]?(CH[A-Za-z0-9_-]+)", name, re.I)
        if match:
            name = match[1]
    position = str(meta.get("sensor_position") or "Not specified")
    if position == "Other (describe)" and meta.get("position_notes"):
        position = str(meta["position_notes"])
    return f"{name} — {position}"


def measurement_tag(labels):
    """Portable, bounded filename component, with collision-resistant truncation."""
    text = "__".join(labels)
    parts = [re.sub(r"[^A-Za-z0-9_-]+", "_", label.replace(" — ", "_")).strip("_-")
             for label in labels]
    tag = "__".join(p for p in parts if p) or "measurement"
    if len(tag) > 160:
        tag = tag[:140].rstrip("_-") + "_" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    return tag


def make_plot(
    df: pd.DataFrame,
    traces: dict[str, pd.DataFrame],
    limits: dict[str, float],
    mean_flag: float,
    baseline: float,
    out_path: str,
    humidity: pd.DataFrame | None = None,
    quiet: bool = False,
    period_title: str | None = None,
    sensor_positions: dict | None = None,
) -> None:
    def display_label(sensor):
        position = (sensor_positions or {}).get(str(sensor), {}).get("sensor_position", "Not specified")
        return str(sensor) if position == "Not specified" else f"{sensor} — {position}"
    ev = worst_event(traces)
    hm = heatmap_table(traces)

    n_panels = (1 + len(traces)
                + (1 if humidity is not None else 0)
                + (1 if ev is not None else 0)
                + (1 if hm is not None else 0))

    fig, axes = plt.subplots(n_panels, 1, figsize=(13, 3.2 * n_panels))
    axes = np.atleast_1d(axes)
    legend_cols = 2 if df.shape[1] <= 8 else 4
    i = 0

    # --- top panel: raw temperatures (envelope on long records) ---
    ax0 = axes[i]; i += 1
    bin_raw = plot_bin(df.index)
    if bin_raw is not None:
        lo, hi = df.resample(bin_raw).min(), df.resample(bin_raw).max()
        mid = df.resample(bin_raw).mean()
    for s in df.columns:
        color = ax0._get_lines.get_next_color()
        if bin_raw is None:
            _draw_series(ax0, df[s], binned=False, lw=0.6, color=color,
                         label=display_label(s))
        else:
            ax0.fill_between(lo.index, lo[s].values, hi[s].values,
                             color=color, alpha=0.22, lw=0, rasterized=True)
            ax0.plot(mid.index, mid[s].values, lw=0.8, color=color, label=display_label(s))
    ax0.axhspan(baseline - 1.5, baseline + 1.5, color="green", alpha=0.08,
                label=f"{baseline:g} +/- 1.5 C")
    ax0.axhline(baseline, color="grey", ls="--", lw=0.7)
    ax0.set_ylabel("Temperature (°C)")
    ax0.set_title("Room temperature"
                  + (" (binned min–max envelope + mean)" if bin_raw is not None else ""))
    ax0.legend(loc="upper right", fontsize=8, ncol=legend_cols)

    # --- one panel per window: DeltaT trace, with that window's limit ---
    for w_label, trace in traces.items():
        ax = axes[i]; i += 1
        ax.sharex(ax0)
        bin_t = plot_bin(trace.index)
        plot_df = trace if bin_t is None else trace.resample(bin_t).max()
        for s in plot_df.columns:
            _draw_series(ax, plot_df[s], binned=bin_t is not None, lw=0.7,
                         label=display_label(s), rasterized=len(plot_df) > 20000)
        limit = limits.get(w_label)
        if limit is not None:
            ax.axhline(limit, color="red", ls="-", lw=1.0,
                       label=f"limit {limit:g} °C")
        else:
            ax.axhline(mean_flag, color="red", ls="--", lw=0.9,
                       label=f"flag {mean_flag:g} °C")
        ax.set_ylabel("ΔT (°C)")
        ax.set_title(f"Sliding-window ΔT — {w_label} window (fixed elapsed time)"
                     + (" (bin max)" if bin_t is not None else ""))
        ax.legend(loc="upper right", fontsize=8, ncol=legend_cols)

    # --- humidity panel (context only, never analysed) ---
    if humidity is not None:
        ax = axes[i]; i += 1
        ax.sharex(ax0)
        bin_h = plot_bin(humidity.index)
        if bin_h is not None:
            hlo, hhi = humidity.resample(bin_h).min(), humidity.resample(bin_h).max()
            hmid = humidity.resample(bin_h).mean()
        for s in humidity.columns:
            color = ax._get_lines.get_next_color()
            if bin_h is None:
                _draw_series(ax, humidity[s], binned=False, lw=0.6, color=color,
                             label=str(s))
            else:
                ax.fill_between(hlo.index, hlo[s].values, hhi[s].values,
                                color=color, alpha=0.22, lw=0, rasterized=True)
                ax.plot(hmid.index, hmid[s].values, lw=0.8, color=color, label=str(s))
        ax.set_ylabel("RH (%)")
        ax.set_title("Relative humidity (context)")
        ax.legend(loc="upper right", fontsize=8, ncol=legend_cols)

    # --- zoom on the worst short-window event (own time axis) ---
    if ev is not None:
        w_label, sensor, t_end, val = ev
        w = pd.Timedelta(w_label)
        ax = axes[i]; i += 1
        window_view = df.loc[t_end - 3 * w: t_end + 1.5 * w]
        for s in window_view.columns:
            seg = window_view[s].dropna()
            if len(seg):
                ax.plot(seg.index, seg.values, lw=0.9, label=display_label(s))
        t_start = t_end - w
        ax.axvspan(t_start, t_end, color="red", alpha=0.12,
                   label=f"worst {w_label} window")
        ax.set_ylabel("Temperature (°C)")
        ax.set_title(f"Worst event — {display_label(sensor)}: ΔT({w_label}) = {val:.2f} °C, "
                     f"window ending {t_end:%Y-%m-%d %H:%M}")
        ax.legend(loc="upper right", fontsize=8, ncol=legend_cols)

    # --- month x hour heatmap of short-window DeltaT (long records only) ---
    if hm is not None:
        w_label, tbl = hm
        ax = axes[i]; i += 1
        # Months outside the record are kept (they show what the record does NOT
        # cover) but masked grey instead of being coloured as data.
        data = np.ma.masked_invalid(tbl.values)
        cmap = plt.get_cmap("magma").copy()
        cmap.set_bad("#dddddd")
        vmin = float(np.nanmin(tbl.values))
        vmax = max(float(np.nanmax(tbl.values)), vmin + 0.1)  # >= one resolution step
        im = ax.imshow(data, aspect="auto", origin="lower", cmap=cmap,
                       vmin=vmin, vmax=vmax)
        ax.set_xticks(range(len(tbl.columns)))
        ax.set_xticklabels(tbl.columns)
        ax.set_yticks(range(0, 24, 3))
        ax.set_yticklabels(range(0, 24, 3))
        ax.set_xlabel("Month")
        ax.set_ylabel("Hour of day")
        ax.set_title(f"Median ΔT({w_label}) by month and hour of day")
        cbar = fig.colorbar(im, ax=ax, pad=0.01, label=f"median ΔT({w_label}) (°C)")
        cbar.formatter.set_useOffset(False)  # no 1e-15+3e-1 notation
        cbar.update_ticks()

    labels = [measurement_label(s, (sensor_positions or {}).get(str(s), {}), short_id=len(df.columns) == 1) for s in df.columns]
    heading = " | ".join(labels)
    if len(heading) > 150:
        heading = heading[:147] + "…"
    fig.suptitle(heading + ("\n" + period_title if period_title else ""), fontsize=11)
    fig.tight_layout(rect=(0, 0, 1, 0.96 if not period_title else 0.94))
    fig.savefig(out_path, dpi=120)
    plt.close(fig)
    if not quiet:
        print(f"  plot saved -> {out_path}")


def make_overview(combined: pd.DataFrame, limits: dict[str, float],
                  out_path: Path, key_col: str) -> None:
    """One bar chart per window comparing every room/file against the limits.

    The combined CSV answers detailed questions; this figure answers the first
    one — which rooms are the problem — at a glance, sorted worst first, worst
    sensor per room where a room holds several.
    """
    agg = (combined.groupby([key_col, "window"], sort=False)
           .agg(dT_max_C=("dT_max_C", "max"), dT_p95_C=("dT_p95_C", "max"))
           .reset_index())
    windows = sorted(agg["window"].unique(), key=lambda w: pd.Timedelta(w))
    if not windows:
        return

    width = max(8.0, 0.35 * agg[key_col].nunique() + 2)
    fig, axes = plt.subplots(len(windows), 1,
                             figsize=(width, 3.4 * len(windows)), squeeze=False)

    for ax, w_label in zip(axes[:, 0], windows):
        sub = agg[agg["window"] == w_label].sort_values("dT_max_C", ascending=False)
        x = np.arange(len(sub))
        ax.bar(x, sub["dT_max_C"], color="steelblue", label="ΔT max")
        ax.plot(x, sub["dT_p95_C"], "o", color="darkorange", ms=4, label="ΔT p95")
        limit = limits.get(w_label)
        if limit is not None:
            ax.axhline(limit, color="red", ls="--", lw=1.0,
                       label=f"limit {limit:g} °C")
        ax.set_xticks(x)
        ax.set_xticklabels(sub[key_col], rotation=90, fontsize=7)
        ax.set_ylabel("ΔT (°C)")
        ax.set_title(f"{w_label} window — worst sensor per {key_col}")
        ax.legend(fontsize=8)

    fig.tight_layout()
    fig.savefig(out_path, dpi=120)
    plt.close(fig)
    print(f"overview chart -> {out_path}")


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------
def parse_limits(specs: list[str] | None) -> dict[str, float]:
    """['1h=1.0','24h=2.0'] -> {'1h': 1.0, '24h': 2.0}."""
    limits: dict[str, float] = {}
    for spec in specs or []:
        try:
            window, value = spec.split("=", 1)
            limits[window.strip()] = float(value)
        except ValueError:
            raise SystemExit(f"--limits expects WINDOW=VALUE (e.g. 1h=1.0), got: {spec!r}")
    return limits


def output_stem(paths: list[str]) -> str:
    """Name outputs after the input, or after the common prefix of a group."""
    stems = [Path(p).stem for p in paths]
    if len(stems) == 1:
        return stems[0]
    prefix = os.path.commonprefix(stems).rstrip("_-") or "combined"
    return f"{prefix}_{len(stems)}sensors"


# Outputs of this script and of the older RT-analysis_script.py, which would
# otherwise be re-read as if they were data.
LEGACY_OUTPUTS = frozenset({
    "window_delta_T_summary.csv",
    "sensor_window_delta_T_max.csv",
    "sliding_window_delta_T.csv",
    "temperature_humidity_correlation.csv",
})

# 2019CH1A -> year 2019, room CH1A
ROOM_RE = re.compile(r"^(?P<year>(?:19|20)\d{2})[ _-]?(?P<room>.+)$")


def discover_inputs(folder: Path) -> list[Path]:
    """Data CSVs beside the script, ignoring this script's own summary outputs."""
    return sorted(
        (p for p in folder.iterdir()
         if p.is_file()
         and p.suffix.lower() == ".csv"
         and not p.name.startswith(".")
         and not p.stem.endswith("_dT_summary")
         and p.name not in LEGACY_OUTPUTS),
        key=lambda p: p.name,
    )


def room_key(path: str | Path) -> str:
    """Room identifier from a filename: '2019CH1A' -> 'CH1A'."""
    stem = Path(path).stem
    m = ROOM_RE.match(stem)
    return m.group("room") if m else stem


def file_year(path: str | Path) -> str:
    """Year from a filename, or '' when the name carries none."""
    m = ROOM_RE.match(Path(path).stem)
    return m.group("year") if m else ""


def group_by_room(paths: list[Path]) -> dict[str, list[Path]]:
    """Group files by room, each room's files ordered chronologically."""
    rooms: dict[str, list[Path]] = {}
    for p in paths:
        rooms.setdefault(room_key(p), []).append(p)
    for key in rooms:
        rooms[key].sort(key=lambda p: (file_year(p), p.name))
    return dict(sorted(rooms.items()))


CONSOLE_COLS = ["sensor", "window", "dT_max_C", "dT_max_time", "dT_p95_C",
                "dT_mean_C", "limit_C", "pct_windows_gt_limit", "compliant"]
QUALITY_COLS = ["sensor", "span_start", "span_end", "coverage_pct", "largest_gap"]


def period_bounds(start=None, end=None):
    """Parse local timestamps; date-only end includes the whole day."""
    def parse(value, is_end):
        field = "Period end" if is_end else "Period start"
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        error = (f"{field}: invalid value {value!r}. Use YYYY-MM-DD, YYYY/MM/DD, DD.MM.YYYY or YYYY.MM.DD., "
                 "optionally followed by HH:MM[:SS]. Example: 2025-07-31 18:00. "
                 "For the entire last day, enter the date only.")
        if not isinstance(value, str):
            raise ValueError(error)
        match = re.fullmatch(
            r"(?P<date>\d{4}-\d{1,2}-\d{1,2}|\d{4}/\d{1,2}/\d{1,2}|\d{1,2}\.\d{1,2}\.\d{4}\.?|\d{4}\.\d{1,2}\.\d{1,2}\.?)"
            r"(?:(?:\s+|T|,\s*)(?P<h>\d{1,2}):(?P<m>\d{2})(?::(?P<s>\d{2}))?)?",
            value.strip())
        if not match:
            raise ValueError(error)
        date = match["date"].rstrip(".")
        if "." in date:
            parts = date.split(".")
            if len(parts[0]) == 4:
                year, month, day = map(int, parts)
            else:
                day, month, year = map(int, parts)
        else:
            year, month, day = map(int, re.split(r"[-/]", date))
        try:
            ts = pd.Timestamp(year=year, month=month, day=day)
            if match["h"] is None:
                if is_end:
                    ts += pd.Timedelta(days=1) - pd.Timedelta(nanoseconds=1)
            else:
                h, m, sec = int(match["h"]), int(match["m"]), int(match["s"] or 0)
                if h == 24 and m == sec == 0 and is_end:
                    # End-of-day shorthand, not a reading at the next midnight.
                    ts += pd.Timedelta(days=1) - pd.Timedelta(nanoseconds=1)
                elif h < 24 and m < 60 and sec < 60:
                    ts += pd.Timedelta(hours=h, minutes=m, seconds=sec)
                else:
                    raise ValueError(error)
        except (ValueError, OverflowError) as exc:
            raise ValueError(error) from exc
        return ts
    lo, hi = parse(start, False), parse(end, True)
    if lo is not None and hi is not None and lo > hi:
        raise ValueError(f"Period start {start!r} must not be later than period end {end!r}.")
    return lo, hi


def select_period(frame, args):
    """Select inclusive bounds without mutating input. Match the data timezone."""
    lo, hi = period_bounds(getattr(args, "period_start", None), getattr(args, "period_end", None))
    if frame.index.tz is not None:
        if lo is not None:
            lo = lo.tz_localize(frame.index.tz)
        if hi is not None:
            hi = hi.tz_localize(frame.index.tz)
    mask = np.ones(len(frame), dtype=bool)
    if lo is not None:
        mask &= frame.index >= lo
    if hi is not None:
        mask &= frame.index <= hi
    return frame.loc[mask]


def audit_input(path, time_col="timestamp"):
    """Audit the original row order before sorting/deduplication (full input)."""
    frame = read_csv_tolerant(path)
    col = _find_time_col(frame, time_col)
    if col is None:
        raise ValueError(f"{path}: no timestamp column")
    stamps = pd.to_datetime(frame[col], errors="coerce")
    by_norm = {_norm(c): c for c in frame.columns}
    tidy = "sensorid" in by_norm and any(_matches(c, ("temperaturec", "temperature")) for c in frame.columns)
    groups = frame.groupby(by_norm["sensorid"], sort=False, dropna=False).indices if tidy else {"": np.arange(len(frame))}
    rows, events = [], []
    days = set()
    for sensor, positions in groups.items():
        stamps_group = stamps.iloc[positions]
        valid = stamps_group.dropna()
        days.update(valid.dt.strftime("%Y-%m-%d").unique())
        unique = pd.DatetimeIndex(valid.unique()).sort_values()
        step = infer_step(unique) if len(unique) >= 2 else None
        delta = valid.diff()
        duplicates = valid.duplicated(keep="first")
        backwards = delta < pd.Timedelta(0)
        gaps = unique.to_series().diff().dropna()
        irregular = gaps[gaps != step] if step is not None else gaps.iloc[:0]
        rows.append({
            "source_file": str(path), "sensor_id": str(sensor), "scope": "full input before cleaning",
            "parsed_rows": len(positions), "invalid_timestamps": int(stamps_group.isna().sum()),
            "duplicate_timestamp_rows": int(duplicates.sum()), "backward_clock_steps": int(backwards.sum()),
            "unique_timestamps": len(unique), "first_timestamp": unique[0] if len(unique) else None,
            "last_timestamp": unique[-1] if len(unique) else None, "median_interval": step,
            "irregular_intervals": len(irregular), "largest_interval": gaps.max() if len(gaps) else None,
        })
        def row_events(mask, kind):
            for idx in mask.index[mask]:
                events.append({"source_file": str(path), "sensor_id": str(sensor), "event": kind,
                               "parsed_row": int(idx) + 1, "timestamp": frame.loc[idx, col],
                               "interval": str(delta.get(idx, "")) if kind == "backward_clock_step" else ""})
        row_events(stamps_group.isna(), "invalid_timestamp")
        row_events(duplicates, "duplicate_timestamp")
        row_events(backwards, "backward_clock_step")
        for timestamp, gap in irregular.items():
            events.append({"source_file": str(path), "sensor_id": str(sensor), "event": "irregular_interval",
                           "parsed_row": None, "timestamp": timestamp, "interval": str(gap)})
    return rows, events, days


def write_input_quality(paths, out_dir, time_col):
    rows, events = [], []
    for path in paths:
        try:
            r, e, _ = audit_input(path, time_col)
            rows.extend(r)
            events.extend(e)
        except Exception as exc:
            rows.append({"source_file": str(path), "audit_error": str(exc)})
    pd.DataFrame(rows).to_csv(out_dir / "input_data_quality.csv", index=False)
    pd.DataFrame(events, columns=["source_file", "sensor_id", "event", "parsed_row",
                                 "timestamp", "interval"]).to_csv(out_dir / "input_quality_events.csv", index=False)
    for row in rows:
        if "audit_error" in row:
            print(f"  ! Quality audit failed: {row['source_file']}: {row['audit_error']}")
        elif any(row[k] for k in ("invalid_timestamps", "duplicate_timestamp_rows", "backward_clock_steps", "irregular_intervals")):
            print(f"  ! Data quality: {Path(row['source_file']).name}: "
                  f"{row['invalid_timestamps']} invalid timestamps, {row['duplicate_timestamp_rows']} duplicates, "
                  f"{row['backward_clock_steps']} backward steps, {row['irregular_intervals']} irregular intervals.")


def run_group(paths: list[str], args: argparse.Namespace, out_dir: Path, stem: str,
              quiet: bool = False, merge_as: str | None = None) -> pd.DataFrame:
    """Analyse one group of files together and write its summary + plot.

    A group is one room's sensors (or one room-year file). Files given on the
    command line form a single group; a bare run groups them by room.

    `merge_as` stacks the files into one continuous series of that name instead of
    treating each as a separate sensor — that is how a room's years are joined.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    write_input_quality(paths, out_dir, args.time_col)
    if merge_as:
        df = load_merged(paths, merge_as, time_col=args.time_col)
    else:
        df = load_wide(paths, time_col=args.time_col)

    # Metadata describes the actual analysis series, never changes its values.
    assigned = getattr(args, "sensor_positions", {}) or {}
    file_position = getattr(args, "single_csv_position", None) or {}
    positions = {}
    position_rows = []
    for sensor in df.columns:
        name = str(sensor)
        meta = assigned.get(name, file_position)
        position = meta.get("sensor_position", "Not specified")
        notes = meta.get("position_notes", "")
        positions[name] = {"sensor_position": position, "position_notes": notes}
        position_rows.append({"sensor": name, **positions[name],
                              "source_files": ";".join(df.attrs.get("sensor_sources", {}).get(name, paths))})
    unknown = set(assigned) - set(positions)
    if unknown:
        raise ValueError(f"Sensor metadata no longer matches loaded data: {sorted(unknown)}")
    pd.DataFrame(position_rows, columns=["sensor", "sensor_position", "position_notes", "source_files"]).to_csv(
        out_dir / "sensor_positions.csv", index=False)

    selected = bool(getattr(args, "period_start", None) or getattr(args, "period_end", None))
    restrict = selected and getattr(args, "restrict_analysis", False)
    if restrict:
        df = select_period(df, args)
        if df.empty:
            print("  ! No readings in the selected analysis period.")
            return pd.DataFrame()
    before = df
    df, dropped_readings = clean_readings(df, args.keep_fault_values, args.valid_range)
    cleaning = []
    for sensor in df.columns:
        series = before[sensor]
        fault = series.isin(FAULT_VALUES) if not args.keep_fault_values else pd.Series(False, index=series.index)
        outside = ((series < args.valid_range[0]) | (series > args.valid_range[1])) if args.valid_range is not None else pd.Series(False, index=series.index)
        cleaning.append({"sensor": sensor, **positions[str(sensor)], "scope": "selected period" if restrict else "full record",
                         "non_null_before_filter": int(series.notna().sum()),
                         "fault_code_readings": int(fault.sum()), "out_of_range_readings": int(outside.sum()),
                         "removed_by_filter": int((fault | outside).sum()),
                         "retained_readings": int(df[sensor].notna().sum())})
    pd.DataFrame(cleaning).to_csv(out_dir / "reading_quality.csv", index=False)
    del before
    for col, n in dropped_readings.items():
        # Always reported, batch or not: silently deleting readings would be worse
        # than the 100 K DeltaT it prevents.
        print(f"  ! {col}: blanked {n:,} fault/out-of-range reading(s).")

    humidity = None
    if args.with_humidity:
        try:
            humidity = load_humidity(paths, merge_as=merge_as, time_col=args.time_col)
        except Exception as exc:
            print(f"  ! humidity panel skipped: {type(exc).__name__}: {exc}")

    if len(df) < 2:
        print("  ! Fewer than two timestamps in the analysis period; no valid windows.")
        return pd.DataFrame()
    step = infer_step(df.index)

    if not quiet:
        print(f"Loaded {len(df)} samples x {df.shape[1]} sensors "
              f"({', '.join(map(str, df.columns))})")
        print(f"Sampling interval (median): {step}")
        print(f"Record span: {df.index[0]} -> {df.index[-1]} "
              f"({df.index[-1] - df.index[0]})")
        coverage = df.notna().sum()
        print("Readings per sensor: "
              + ", ".join(f"{s}={int(n):,}" for s, n in coverage.items()) + "\n")

    rejected_path = out_dir / "rejected_windows.csv"
    rejected_columns = ["sensor", "window", "window_start", "window_end", "observed_readings",
                        "expected_readings", "coverage_pct", "insufficient_coverage", "excessive_gap"]
    pd.DataFrame(columns=rejected_columns).to_csv(rejected_path, index=False)
    def write_rejected(sensor, label, rows):
        rows.insert(0, "sensor", sensor)
        rows.insert(1, "window", label)
        rows.to_csv(rejected_path, mode="a", index=False, header=False)
    summary, traces = analyse(df, args.windows, args.mean_flag, args.limits,
                              args.min_coverage, args.max_gap_factor, write_rejected,
                              getattr(args, "warning_fraction", 0.8))
    if not summary.empty:
        for key in ("sensor_position", "position_notes"):
            summary[key] = summary["sensor"].map(lambda sensor: positions[str(sensor)][key])
        quality_cols = ["sensor", "sensor_position", "position_notes", "window", "sampling_step", "n_windows_candidates", "n_windows",
                        "n_windows_invalid", "n_windows_dropped_coverage", "n_windows_dropped_gap",
                        "pct_windows_invalid", "min_coverage", "maximum_allowed_gap", "coverage_pct", "largest_gap"]
        summary[quality_cols].to_csv(out_dir / "window_quality.csv", index=False)
    else:
        pd.DataFrame(columns=["sensor", "window", "n_windows_candidates", "n_windows"]).to_csv(out_dir / "window_quality.csv", index=False)

    if not summary.empty:
        summary["analysis_period_start"] = getattr(args, "period_start", None) if restrict else None
        summary["analysis_period_end"] = getattr(args, "period_end", None) if restrict else None
        summary["analysis_scope"] = "selected period" if restrict else "full record"

    if not quiet and len(summary):
        print("=== Sliding-window DeltaT summary ===")
        disp = summary[CONSOLE_COLS].copy()
        disp["dT_max_time"] = (pd.to_datetime(disp["dT_max_time"])
                               .dt.strftime("%Y-%m-%d %H:%M").fillna(""))
        print(disp.to_string(index=False))

        print("\n=== Data quality ===")
        qual = summary.drop_duplicates("sensor")[QUALITY_COLS].copy()
        for c in ("span_start", "span_end"):
            qual[c] = pd.to_datetime(qual[c]).dt.strftime("%Y-%m-%d %H:%M")
        print(qual.to_string(index=False))

        invalid = int(summary["n_windows_invalid"].sum())
        print(f"\nFixed elapsed time; {invalid:,} invalid candidate windows.")

        if df.shape[1] >= 2 and not args.same_room:
            print(f"\n(AIM 3 inter-sensor spread skipped: the {df.shape[1]} inputs are "
                  f"treated as separate rooms. Pass --same-room if they share one room.)")
        elif args.same_room:
            spread = inter_sensor_spread(df, step)
            if len(spread):
                print(f"\n=== Inter-sensor spread (AIM 3, {df.shape[1]} sensors, one room) ===")
                print(f"max instantaneous spread : {spread.max():.2f} °C")
                print(f"mean instantaneous spread: {spread.mean():.2f} °C")
                print(f"time spread > 1.5 C      : {(spread > 1.5).mean() * 100:.1f} %")
                print(f"(from {len(spread):,} time bins holding >=2 sensors)")

    out_dir.mkdir(parents=True, exist_ok=True)
    summary_path = out_dir / f"{stem}_dT_summary.csv"
    summary.to_csv(summary_path, index=False)
    if not quiet:
        print(f"\nsummary saved -> {summary_path}")

    labels = [measurement_label(name, meta, short_id=len(positions) == 1) for name, meta in positions.items()]
    plot_path = out_dir / f"{measurement_tag(labels)}_dT_plot.png"
    plot_df = select_period(df, args) if selected else df
    plot_traces = traces
    if selected:
        # Display only windows fully inside the selected plot range. In plot-only
        # mode this never changes the full-record summary.
        plot_traces = {}
        lo, _ = period_bounds(getattr(args, "period_start", None), getattr(args, "period_end", None))
        for label, trace in traces.items():
            view = select_period(trace, args).copy()
            if lo is not None:
                bound = lo.tz_localize(view.index.tz) if view.index.tz is not None else lo
                view.loc[view.index - pd.Timedelta(label) < bound, :] = np.nan
            if len(view):
                plot_traces[label] = view
        if humidity is not None:
            humidity = select_period(humidity, args)
            if humidity.empty:
                humidity = None
    if not plot_df.empty:
        title = None
        if selected:
            title = (f"Displayed: {getattr(args, 'period_start', None) or 'record start'} to "
                     f"{getattr(args, 'period_end', None) or 'record end'} | "
                     f"Summary: {'selected period' if restrict else 'full record'}")
        make_plot(plot_df, plot_traces, args.limits, args.mean_flag, args.baseline,
                  str(plot_path), humidity=humidity, quiet=quiet, period_title=title, sensor_positions=positions)
    else:
        print("  ! No readings in the selected visualization period; plot skipped.")

    if not quiet and len(summary):
        print()
        if args.limits:
            judged = summary[summary["limit_C"].notna()]
            bad = judged[judged["compliant"] == False]  # noqa: E712
            if len(bad):
                print(f"OVER LIMIT: {len(bad)} sensor/window combination(s):")
                for _, r in bad.iterrows():
                    print(f"     {r['sensor']} @ {r['window']}: dT_max {r['dT_max_C']} °C "
                          f"> limit {r['limit_C']:g} °C "
                          f"({r['pct_windows_gt_limit']} % of windows over)")
            elif len(judged):
                print("No limit exceedance among valid windows; inspect invalid-window counts.")
        flagged = summary[summary["flag_mean_gt_thr"]]
        if len(flagged):
            combos = ", ".join(f"{r['sensor']}@{r['window']}" for _, r in flagged.iterrows())
            print(f"note: mean DeltaT > {args.mean_flag:g} °C (tentative AIM 3 flag) "
                  f"for: {combos}")
        elif not args.limits:
            print(f"OK  No sensor/window mean DeltaT exceeds {args.mean_flag:g} °C.")

    return summary


def _result_bits(summary: pd.DataFrame) -> str:
    """One-line per-window digest for the batch progress output."""
    bits = []
    for _, r in summary.iterrows():
        b = f"{r['window']}: max {r['dT_max_C']}, p95 {r['dT_p95_C']}"
        if r["compliant"] is False:
            b += " [OVER LIMIT]"
        elif r["flag_mean_gt_thr"]:
            b += " [FLAG]"
        bits.append(b)
    return ", ".join(bits)


def run_batch(paths: list[Path], args: argparse.Namespace, out_dir: Path) -> None:
    """Analyse every file on its own — one file is one room-year — and combine.

    Each file gets results/<stem>/, and every summary row is collected into one
    table so the whole site can be read at a glance.
    """
    print(f"No input given; analysing {len(paths)} file(s) separately "
          f"(one file = one room-year).\n")

    collected: list[pd.DataFrame] = []
    failures: list[tuple[Path, Exception]] = []

    for n, path in enumerate(paths, start=1):
        try:
            summary = run_group([str(path)], args, out_dir / path.stem, path.stem, quiet=True)
        except Exception as exc:
            # One unreadable file must not abandon the rest of the batch.
            failures.append((path, exc))
            print(f"[{n}/{len(paths)}] {path.name}: FAILED - {type(exc).__name__}: {exc}")
            continue

        if summary.empty:
            # Record shorter than the shortest window: nothing to report, and an
            # empty line in a 61-file batch reads as a silent failure.
            print(f"[{n}/{len(paths)}] {path.name}: no usable window (record too short)")
            continue

        summary.insert(0, "file", path.stem)
        collected.append(summary)
        print(f"[{n}/{len(paths)}] {path.name}: {_result_bits(summary)}")

    if collected:
        combined = pd.concat(collected, ignore_index=True)
        combined_path = out_dir / "all_files_dT_summary.csv"
        combined.to_csv(combined_path, index=False)
        print(f"\ncombined summary ({len(combined)} rows) -> {combined_path}")
        make_overview(combined, args.limits, out_dir / "all_files_dT_overview.png", "file")

        over = combined[combined["compliant"] == False]  # noqa: E712
        flagged = combined[combined["flag_mean_gt_thr"]]
        print(f"{len(collected)} of {len(paths)} file(s) analysed; "
              f"{len(over)} sensor/window combination(s) over limit, "
              f"{len(flagged)} over the mean flag {args.mean_flag:g} °C.")

    if failures:
        print(f"\n{len(failures)} file(s) failed:")
        for path, exc in failures:
            print(f"  {path.name}: {type(exc).__name__}: {exc}")


def run_by_room(paths: list[Path], args: argparse.Namespace, out_dir: Path) -> None:
    """One output per room, with that room's yearly files joined into one record."""
    rooms = group_by_room(paths)
    print(f"Grouping {len(paths)} file(s) into {len(rooms)} room(s); "
          f"each room's years are joined into one continuous record.\n")

    collected: list[pd.DataFrame] = []
    failures: list[tuple[str, Exception]] = []

    for n, (room, files) in enumerate(rooms.items(), start=1):
        years = [file_year(f) or "?" for f in files]
        label = f"{room} ({len(files)} file(s): {years[0]}-{years[-1]})"
        try:
            summary = run_group([str(f) for f in files], args, out_dir / room, room,
                                quiet=True, merge_as=room)
        except Exception as exc:
            failures.append((room, exc))
            print(f"[{n}/{len(rooms)}] {label}: FAILED - {type(exc).__name__}: {exc}")
            continue

        if summary.empty:
            print(f"[{n}/{len(rooms)}] {label}: no usable window (record too short)")
            continue

        summary.insert(0, "room", room)
        # Semicolons, not commas: a comma-joined list forces CSV quoting and reads
        # as if the years were separate columns.
        summary.insert(1, "years", ";".join(years))
        summary.insert(2, "n_files", len(files))
        collected.append(summary)
        print(f"[{n}/{len(rooms)}] {label}: {_result_bits(summary)}")

    if collected:
        combined = pd.concat(collected, ignore_index=True)
        combined_path = out_dir / "all_rooms_dT_summary.csv"
        combined.to_csv(combined_path, index=False)
        print(f"\ncombined summary ({len(combined)} rows) -> {combined_path}")
        make_overview(combined, args.limits, out_dir / "all_rooms_dT_overview.png", "room")

        over = combined[combined["compliant"] == False]  # noqa: E712
        flagged = combined[combined["flag_mean_gt_thr"]]
        print(f"{len(collected)} of {len(rooms)} room(s) analysed; "
              f"{len(over)} room/window combination(s) over limit, "
              f"{len(flagged)} over the mean flag {args.mean_flag:g} °C.")

    if failures:
        print(f"\n{len(failures)} room(s) failed:")
        for room, exc in failures:
            print(f"  {room}: {type(exc).__name__}: {exc}")


def main() -> None:
    p = argparse.ArgumentParser(description="WG14 sliding-window DeltaT analysis.")
    p.add_argument("csv", nargs="*",
                   help="one or more CSVs: logger export, wide, or long/tidy. Files given "
                        "together are treated as several sensors of ONE group (see --merge). "
                        "If omitted, every .csv beside this script is grouped by room and "
                        "each room's years are joined into one record.")
    p.add_argument("--merge", action="store_true",
                   help="treat the given files as ONE room recorded over several periods "
                        "and join them into a single continuous series.")
    p.add_argument("--per-file", action="store_true",
                   help="bare run only: analyse every file on its own (one file = one "
                        "room-year) instead of grouping the years by room.")
    p.add_argument("--windows", nargs="+", default=["1h", "12h", "24h"],
                   help="window widths (default: 1h 12h 24h)")
    p.add_argument("--min-coverage", type=float, default=0.95,
                   help="minimum fraction of expected readings (provisional)")
    p.add_argument("--max-gap-factor", type=float, default=3.0,
                   help="largest permitted gap in inferred sampling steps (provisional)")
    p.add_argument("--limits", nargs="+", default=None, metavar="WINDOW=degC",
                   help="per-window compliance limits on DeltaT_max (AIM 2 — vendor "
                        "tolerances are per timescale), e.g. --limits 1h=1.0 24h=2.0. "
                        "Windows without a limit fall back to the mean flag.")
    p.add_argument("--mean-flag", type=float, default=1.5,
                   help="tentative AIM 3 flag if mean DeltaT exceeds this (C, default 1.5)")
    p.add_argument("--baseline", type=float, default=23.0,
                   help="room set-point for the plot band (C, default 23)")
    p.add_argument("--same-room", action="store_true",
                   help="the given sensors sit in ONE room, so report the AIM 3 "
                        "inter-sensor spread. Off by default: in the Freiburg data one "
                        "channel is one room, and spread across rooms is meaningless.")
    p.add_argument("--with-humidity", action="store_true",
                   help="add a humidity panel to the plot when the logger files carry a "
                        "humidity column (context only, never analysed)")
    p.add_argument("--valid-range", nargs=2, type=float, metavar=("MIN", "MAX"),
                   default=None,
                   help="blank readings outside this range (C), e.g. --valid-range 5 40")
    p.add_argument("--keep-fault-values", action="store_true",
                   help=f"keep the logger's fault codes {FAULT_VALUES} instead of "
                        f"blanking them (they inflate DeltaT to 100 K)")
    p.add_argument("--period-start", default=None, help="YYYY-MM-DD, YYYY/MM/DD, DD.MM.YYYY or YYYY.MM.DD., optionally HH:MM[:SS]")
    p.add_argument("--period-end", default=None, help="YYYY-MM-DD, YYYY/MM/DD, DD.MM.YYYY or YYYY.MM.DD., optionally HH:MM[:SS]")
    p.add_argument("--restrict-analysis", action="store_true", help="apply the selected period to statistics as well as plots")
    p.add_argument("--time-col", default="timestamp")
    p.add_argument("--out-prefix", default=None,
                   help="prefix for output files (default: input stem)")
    p.add_argument("--out-dir", default=None,
                   help="directory for outputs (default: '.', or ./results for a bare run)")
    args = p.parse_args()
    period_bounds(args.period_start, args.period_end)

    args.limits = parse_limits(args.limits)
    for key in args.limits:
        if key not in args.windows:
            print(f"  ! limit given for window {key!r} which is not analysed "
                  f"(windows: {args.windows})")

    script_dir = Path(__file__).resolve().parent

    if args.csv:
        out_dir = Path(args.out_dir) if args.out_dir else Path(".")
        merge_as = None
        if args.merge:
            # Name the joined record after the room the files share.
            keys = {room_key(p) for p in args.csv}
            merge_as = args.out_prefix or (keys.pop() if len(keys) == 1 else "merged")
        stem = args.out_prefix or merge_as or output_stem(args.csv)
        run_group(args.csv, args, out_dir, stem, merge_as=merge_as)
        return

    # Bare run (e.g. the editor's Run button).
    inputs = discover_inputs(script_dir)
    if not inputs:
        raise SystemExit(f"No .csv files found in {script_dir}. Pass a filename explicitly.")
    out_dir = Path(args.out_dir) if args.out_dir else script_dir / "results"
    if args.per_file:
        run_batch(inputs, args, out_dir)
    else:
        run_by_room(inputs, args, out_dir)


if __name__ == "__main__":
    main()