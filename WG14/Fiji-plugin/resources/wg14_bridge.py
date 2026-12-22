"""Fiji bridge for WG14 fixed elapsed-time analysis."""
import base64
import hashlib
import json
import platform
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

if sys.version_info < (3, 10):
    raise RuntimeError("WG14 requires Python 3.10 or newer. Select a CPython executable, not Fiji Jython.")

import numpy as np
import pandas as pd
import matplotlib
import wg14_engine as engine
import wg14_report
from argparse import Namespace


def validate(config):
    windows = config["windows"]
    if not windows or len(windows) != len(set(windows)):
        raise ValueError("Provide distinct window labels, for example: 1h 24h")
    for window in windows:
        duration = pd.Timedelta(window)
        if pd.isna(duration) or duration <= pd.Timedelta(0):
            raise ValueError("Window durations must be positive: " + window)
    limits = engine.parse_limits(config["limits"])
    if set(limits) - set(windows):
        raise ValueError("Each limit label must match an analysed window label exactly.")
    if any(not np.isfinite(v) or v < 0 for v in limits.values()):
        raise ValueError("Limits must be finite and nonnegative.")
    config.setdefault("period_start", "")
    config.setdefault("period_end", "")
    config.setdefault("restrict_analysis", False)
    engine.period_bounds(config["period_start"], config["period_end"])
    if not isinstance(config["restrict_analysis"], bool):
        raise ValueError("restrict_analysis must be true or false")
    config.setdefault("warning_fraction", 0.8)
    if not np.isfinite(config["warning_fraction"]) or not 0 < config["warning_fraction"] < 1:
        raise ValueError("Warning threshold must be between 0 and 100 percent (exclusive).")
    config.setdefault("min_coverage", 0.95)
    config.setdefault("max_gap_factor", 3.0)
    for key in ("min_coverage", "max_gap_factor", "mean_flag", "baseline"):
        if not np.isfinite(config[key]):
            raise ValueError(key + " must be finite")
    if not 0 < config["min_coverage"] <= 1:
        raise ValueError("Minimum coverage must be in (0, 1].")
    if config["max_gap_factor"] < 1:
        raise ValueError("Maximum gap factor must be at least 1.")
    if config["mean_flag"] < 0:
        raise ValueError("Mean flag must be nonnegative.")
    bounds = config.get("valid_range")
    if bounds is not None and (len(bounds) != 2 or not all(np.isfinite(bounds)) or bounds[0] > bounds[1]):
        raise ValueError("Valid range must be two finite values: minimum maximum.")
    if config["mode"] not in ("compare", "merge", "per_file", "by_room"):
        raise ValueError("Unrecognised analysis mode")
    paths = [Path(p).resolve(strict=True) for p in config["inputs"]]
    if not paths or len(paths) != len(set(paths)):
        raise ValueError("Choose one or more distinct input CSV files.")
    if any(not p.is_file() or p.suffix.lower() != ".csv" for p in paths):
        raise ValueError("All inputs must be CSV files.")
    return paths, Namespace(**{**config, "limits": limits})


def plan_jobs(paths, mode):
    if mode == "compare":
        return [(engine.output_stem([str(p) for p in paths]), paths, None)]
    if mode == "merge":
        keys = {engine.room_key(p) for p in paths}
        name = keys.pop() if len(keys) == 1 else "merged"
        return [(name, paths, name)]
    if mode == "per_file":
        return [(p.stem, [p], None) for p in paths]
    return [(room, files, room) for room, files in engine.group_by_room(paths).items()]


def scan_sensors(config, destination):
    """Enumerate actual analysis series with the identical loader/grouping rules."""
    paths = [Path(p).resolve(strict=True) for p in config["inputs"]]
    records = []
    def encode(value):
        return base64.b64encode(str(value).encode("utf-8")).decode("ascii")
    for number, (name, files, merge_as) in enumerate(plan_jobs(paths, config["mode"]), 1):
        try:
            frame = (engine.load_merged(files, merge_as, time_col=config["time_col"])
                     if merge_as else engine.load_wide(files, time_col=config["time_col"]))
            for sensor in frame.columns:
                sources = frame.attrs.get("sensor_sources", {}).get(str(sensor), [str(p) for p in files])
                records.append("\t".join([str(number), encode(name), encode(sensor),
                                          encode("; ".join(sources))]))
        except Exception as exc:
            print(f"  ! Could not identify sensors in {name}: {exc}")
    (destination / "available_sensors.txt").write_text(
        "".join(row + "\n" for row in records), encoding="utf-8")
    print(f"Found {len(records)} analysis sensors.")
    return 0 if records else 3


def validate_positions(config, jobs):
    positions = {}
    raw = config.get("sensor_positions", [])
    if not isinstance(raw, list):
        raise ValueError("sensor_positions must be a list.")
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Each sensor position must be an object.")
        group = item.get("group_number")
        sensor = item.get("sensor")
        position = item.get("sensor_position")
        notes = item.get("position_notes", "")
        if type(group) is not int or not 1 <= group <= len(jobs):
            raise ValueError("Invalid sensor position group number.")
        if not isinstance(sensor, str) or not sensor or not isinstance(position, str) or not position.strip() or not isinstance(notes, str):
            raise ValueError("Invalid sensor position metadata.")
        if position == "Other (describe)" and not notes.strip():
            raise ValueError("Please describe the Other sensor position.")
        assigned = positions.setdefault(group, {})
        if sensor in assigned:
            raise ValueError(f"Duplicate metadata for group {group}, sensor {sensor}.")
        assigned[sensor] = {"sensor_position": position.strip(), "position_notes": notes.strip()}
    return positions


def scan_days(config, destination):
    """Use the same CSV and timestamp parser as the analysis; return dates only."""
    days = set()
    for path in config["inputs"]:
        try:
            frame = engine.read_csv_tolerant(path)
            col = engine._find_time_col(frame, config["time_col"])
            if col is None:
                raise ValueError("No timestamp column found")
            stamps = pd.to_datetime(frame[col], errors="coerce").dropna()
            days.update(stamps.dt.strftime("%Y-%m-%d").unique())
        except Exception as exc:
            print(f"  ! Could not scan dates in {Path(path).name}: {exc}")
    (destination / "available_days.txt").write_text(
        "".join(day + "\n" for day in sorted(days)), encoding="utf-8")
    print(f"Found {len(days)} distinct recording days.")
    return 0 if days else 3


def main(config_path):
    config_path = Path(config_path).resolve()
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if config.get("scan_days_only") is True:
        return scan_days(config, config_path.parent)
    if config.get("scan_sensors_only") is True:
        return scan_sensors(config, config_path.parent)
    paths, args = validate(config)
    jobs = plan_jobs(paths, args.mode)
    positions = validate_positions(config, jobs)
    single_position = config.get("single_csv_position")
    if single_position is not None:
        if len(paths) != 1 or positions or not isinstance(single_position, dict):
            raise ValueError("Single CSV position requires exactly one input and no individual assignments.")
        position = single_position.get("sensor_position")
        notes = single_position.get("position_notes", "")
        if not isinstance(position, str) or not position.strip() or not isinstance(notes, str):
            raise ValueError("Invalid single CSV position metadata.")
        if position == "Other (describe)" and not notes.strip():
            raise ValueError("Please describe the Other sensor position.")
        single_position = {"sensor_position": position.strip(), "position_notes": notes.strip()}
    out = config_path.parent
    manifest = {
        "plugin_version": "1.5.1-dev",
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "versions": {"python": platform.python_version(), "numpy": np.__version__,
                     "pandas": pd.__version__, "matplotlib": matplotlib.__version__},
        "engine_sha256": hashlib.sha256(Path(engine.__file__).read_bytes()).hexdigest(),
        "configuration": config,
        "inputs": [{"path": str(p), "bytes": p.stat().st_size,
                    "modified_ns": p.stat().st_mtime_ns} for p in paths],
        "jobs": [],
    }
    manifest_path = out / "manifest.json"

    def save_manifest():
        temporary = manifest_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(manifest, indent=2, allow_nan=False), encoding="utf-8")
        temporary.replace(manifest_path)

    save_manifest()
    collected = []
    for number, (name, files, merge_as) in enumerate(jobs, 1):
        # Prefix with an index: names can collide across directories and filesystems.
        safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)[:100] or "group"
        stem = "%03d_%s" % (number, safe_name)
        destination = out / stem
        item = {"group": name, "inputs": [str(p) for p in files], "output_directory": stem}
        manifest["jobs"].append(item)
        print("[%d/%d] %s" % (number, len(jobs), name), flush=True)
        try:
            job_args = Namespace(**{**vars(args), "sensor_positions": positions.get(number, {}),
                                    "single_csv_position": single_position})
            summary = engine.run_group([str(p) for p in files], job_args, destination,
                                       safe_name, quiet=True, merge_as=merge_as)
            item["status"] = "ok" if not summary.empty and summary["n_windows"].sum() else "no_valid_windows"
            item["valid_windows"] = int(summary["n_windows"].sum()) if not summary.empty else 0
            if not summary.empty:
                summary.insert(0, "group", name)
                summary.insert(1, "source_files", ";".join(str(p) for p in files))
                summary["output_directory"] = stem
                collected.append(summary)
                for _, row in summary.iterrows():
                    if row["n_windows"] == 0:
                        print("  %s @ %s: NO VALID WINDOWS; compliance undetermined" % (row["sensor"], row["window"]))
                    else:
                        result = "no limit supplied" if pd.isna(row["limit_C"]) else ("within limit in valid windows only" if row["compliant"] else "OVER LIMIT")
                        print("  %s @ %s: max %.2f C; %s; %d windows" %
                              (row["sensor"], row["window"], row["dT_max_C"], result, row["n_windows"]))
                    print("    Invalid candidate windows: %d / %d" % (row["n_windows_invalid"], row["n_windows_candidates"]))
            if args.same_room and args.mode == "compare":
                frame = engine.load_wide([str(p) for p in files], time_col=args.time_col)
                frame, _ = engine.clean_readings(frame, args.keep_fault_values, args.valid_range)
                if args.restrict_analysis:
                    frame = engine.select_period(frame, args)
                spread = engine.inter_sensor_spread(frame, engine.infer_step(frame.index)) if len(frame) >= 2 else pd.Series(dtype=float)
                if len(spread):
                    spread.rename("spread_C").to_csv(destination / "inter_sensor_spread.csv", index_label="timestamp")
                    print("  Same-room spread: max %.2f C, mean %.2f C (%d bins with >=2 sensors)" %
                          (spread.max(), spread.mean(), len(spread)))
                else:
                    print("  Same-room spread: no bins with >=2 sensors.")
        except Exception as exc:
            item.update(status="failed", error="%s: %s" % (type(exc).__name__, exc))
            traceback.print_exc()
        save_manifest()
        sys.stdout.flush()

    # Consolidate quality summaries even for groups without valid analysis windows.
    for filename in ("input_data_quality.csv", "reading_quality.csv", "window_quality.csv", "sensor_positions.csv"):
        tables = []
        for job in manifest["jobs"]:
            report = out / job["output_directory"] / filename
            if report.is_file():
                table = pd.read_csv(report)
                table.insert(0, "group", job["group"])
                tables.append(table)
        if tables:
            pd.concat(tables, ignore_index=True).to_csv(out / ("all_groups_" + filename), index=False)
    combined = pd.DataFrame()
    # A single input is a measurement, not a comparison. Remove any stale
    # overview if this bridge is rerun in an existing results directory.
    if len(paths) == 1:
        (out / "all_groups_dT_overview.png").unlink(missing_ok=True)
    if collected:
        combined = pd.concat(collected, ignore_index=True)
        combined.to_csv(out / "all_groups_dT_summary.csv", index=False)
        if len(paths) > 1 and combined["dT_max_C"].notna().any():
            engine.make_overview(combined, args.limits, out / "all_groups_dT_overview.png", "group")
    failed = sum(job["status"] == "failed" for job in manifest["jobs"])
    usable = sum(job["status"] == "ok" for job in manifest["jobs"])
    empty = sum(job["status"] == "no_valid_windows" for job in manifest["jobs"])
    manifest.update(finished_utc=datetime.now(timezone.utc).isoformat(),
                    status="partial_failure" if failed else ("no_valid_windows" if not usable else ("completed_with_skips" if empty else "completed")))
    try:
        report = wg14_report.create_report(out, manifest, combined)
        manifest["pdf_report"] = report.name
        print(f"PDF report -> {report}")
    except Exception as exc:
        manifest["pdf_report_error"] = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
        save_manifest()
        print("Analysis files saved, but PDF report generation failed.", flush=True)
        return 2
    save_manifest()
    print("Finished: %d usable, %d failed, %d without valid windows.\nResults: %s" %
          (usable, failed, empty, out), flush=True)
    return 2 if failed else (3 if not usable else (4 if empty else 0))


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1]))
    except Exception:
        traceback.print_exc()
        sys.exit(1)
