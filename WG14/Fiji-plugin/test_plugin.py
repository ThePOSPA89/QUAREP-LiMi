"""Numerical and Java-to-Python integration checks; uses synthetic data only."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("MPLCONFIGDIR", str(ROOT / "build" / "matplotlib"))
import numpy as np
import pandas as pd

spec = importlib.util.spec_from_file_location("wg14_engine", ROOT / "resources" / "wg14_engine.py")
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)
IJ = Path(os.environ.get("WG14_IJ_JAR", str(ROOT.parent / "deps" / "ij-1.54p.jar"))).resolve()
CLASSPATH = os.pathsep.join([str(ROOT / "dist" / "WG14_Temperature_Analysis.jar"), str(IJ)])


def fixture(path, start="2024-01-01", periods=301, offset=0):
    index = pd.date_range(start, periods=periods, freq="5min")
    values = 20 + offset + np.arange(periods) / 100
    pd.DataFrame({"Time": index, "Temperature(C)": values, "Humidity(%)": 45}).to_csv(path, index=False)
    return path


class NumericalChecks(unittest.TestCase):
    def test_measurement_names(self):
        self.assertEqual(engine.measurement_label("2022CH1A", {"sensor_position": "Microscope table"}, True),
                         "CH1A — Microscope table")
        self.assertEqual(engine.measurement_label("2022CH1A", {"sensor_position": "Inside incubator"}, False),
                         "2022CH1A — Inside incubator")
        self.assertEqual(engine.measurement_tag(["CH1A — Microscope stage / sample vicinity"]),
                         "CH1A_Microscope_stage_sample_vicinity")
        self.assertEqual(engine.measurement_tag(["CH1A — Not specified"]), "CH1A_Not_specified")
        self.assertLessEqual(len(engine.measurement_tag(["CH1A — " + "x" * 300])), 160)

    def test_severity_boundaries(self):
        self.assertEqual(engine.severity_counts(pd.Series([0., .8, .9, 1., 1.1]), 1.),
                         ("High", 2, 2, 1))
        self.assertEqual(engine.severity_counts(pd.Series([.8]), 1.), ("OK", 1, 0, 0))
        self.assertEqual(engine.severity_counts(pd.Series([1.]), 1.), ("Medium", 0, 1, 0))
        self.assertEqual(engine.severity_counts(pd.Series([1.0001]), 1.), ("High", 0, 0, 1))
        self.assertEqual(engine.severity_counts(pd.Series([0., .1]), 0.), ("High", 1, 0, 1))
        self.assertEqual(engine.severity_counts(pd.Series([.7]), None), ("No limit supplied", None, None, None))
        self.assertEqual(engine.severity_counts(pd.Series([], dtype=float), 1.), ("Not assessable", None, None, None))


    def test_inclusive_endpoints_and_brute_force(self):
        series = pd.Series(np.arange(25, dtype=float), index=pd.date_range("2024", periods=25, freq="5min"))
        result, _ = engine.analyse(series.to_frame("room"), ["1h"], 1.5, {"1h": 12.0})
        row = result.iloc[0]
        self.assertEqual(row.n_samples, 13)
        self.assertEqual(row.n_windows, 13)
        self.assertEqual(row.dT_max_C, 12)
        self.assertTrue(row.compliant)  # threshold equality is compliant
        rng = np.random.default_rng(4)
        series = pd.Series(rng.normal(size=100), index=pd.date_range("2024", periods=100, freq="5min"))
        actual, _, _, _ = engine.time_window_delta_t(series, pd.Timedelta("1h"), pd.Timedelta("5min"))
        expected = [max(series.iloc[i:i+13])-min(series.iloc[i:i+13]) for i in range(88)]
        np.testing.assert_allclose(actual.dropna().values, expected)

    def test_missing_data_never_extend_window(self):
        index = pd.to_datetime("2024-01-01") + pd.to_timedelta(list(range(0, 60, 5)) + [90, 95, 100], unit="min")
        series = pd.Series(np.array(list(range(0, 60, 5)) + [90, 95, 100]) / 100, index=index)
        result, traces = engine.analyse(series.to_frame("room"), ["1h"], 1.5)
        self.assertEqual(result.iloc[0].n_windows, 0)
        self.assertEqual(result.iloc[0].n_windows_invalid, 3)
        self.assertTrue(traces["1h"]["room"].isna().all())
        # Relax quality checks independently: fixed elapsed duration still holds.
        result, traces = engine.analyse(series.to_frame("room"), ["1h"], 1.5,
                                        min_coverage=0.1, max_gap_factor=10)
        self.assertAlmostEqual(traces["1h"]["room"].loc[index[12]], 0.6)
        self.assertLessEqual(result.iloc[0].dT_max_C, 0.6)

    def test_coverage_and_gap_independently(self):
        index = pd.date_range("2024", periods=61, freq="min")
        series = pd.Series(np.arange(61, dtype=float), index=index)
        series = series.drop(index[20:23])
        row = engine.analyse(series.to_frame("room"), ["1h"], 1.5)[0].iloc[0]
        self.assertEqual(row.n_windows_dropped_coverage, 0)  # 58/61 >= 95%
        self.assertEqual(row.n_windows_dropped_gap, 1)  # 4 min gap > 3 min
        self.assertEqual(row.n_windows_invalid, 1)
        self.assertTrue(pd.isna(row.compliant))
        series = pd.Series(np.arange(61, dtype=float), index=index).drop(index[[5, 15, 25, 35]])
        row = engine.analyse(series.to_frame("room"), ["1h"], 1.5)[0].iloc[0]
        self.assertEqual(row.n_windows_dropped_gap, 0)
        self.assertEqual(row.n_windows_dropped_coverage, 1)
        self.assertEqual(row.n_windows_invalid, 1)

    def test_irregular_sampling_brute_force(self):
        index = pd.date_range("2024", periods=100, freq="min").delete([8, 17, 26, 55])
        series = pd.Series(np.random.default_rng(8).normal(size=len(index)), index=index)
        width, step = pd.Timedelta("1h"), pd.Timedelta("1min")
        actual, _, _, _ = engine.time_window_delta_t(series, width, step)
        for end in index:
            start = end - width
            window = series.loc[start:end]
            gaps = window.index.to_series().diff().dropna()
            valid = (start >= index[0] and len(window) >= 0.95 * 61
                     and window.index[0] - start <= 3 * step
                     and (gaps <= 3 * step).all())
            if valid:
                self.assertAlmostEqual(actual.loc[end], window.max() - window.min())
            else:
                self.assertTrue(pd.isna(actual.loc[end]))

    def test_gap_guard(self):
        index = pd.date_range("2024", periods=40, freq="5min")
        index = index[:20].append(index[20:] + pd.Timedelta("2d"))
        data = pd.DataFrame({"room": np.arange(40, dtype=float)}, index=index)
        result, _ = engine.analyse(data, ["1h"], 1.5)
        self.assertEqual(result.iloc[0].n_windows_dropped_gap, 9)
        self.assertEqual(result.iloc[0].n_windows_dropped_coverage, 12)
        self.assertEqual(result.iloc[0].n_windows_invalid, 12)
        self.assertEqual(result.iloc[0].n_windows, 16)

    def test_fault_filter_and_range(self):
        frame = pd.DataFrame({"room": [-40., 60., 20., 41., np.nan]})
        clean, counts = engine.clean_readings(frame, valid_range=(5, 40))
        self.assertEqual(counts, {"room": 3})
        self.assertEqual(clean.room.notna().sum(), 1)
        kept, _ = engine.clean_readings(frame, keep_faults=True)
        self.assertEqual(kept.room.notna().sum(), 4)


class LauncherChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="wg14 test ü ")
        self.folder = Path(self.temp.name)
        self.input1 = fixture(self.folder / "2024CH1A.csv")
        self.input2 = fixture(self.folder / "2025CH1A.csv", "2025-01-01", offset=1)

    def tearDown(self):
        self.temp.cleanup()

    def run_plugin(self, mode="compare", inputs=None, **kwargs):
        out = self.folder / ("results " + str(len(list(self.folder.glob("results*")))))
        out.mkdir()
        config = dict(mode=mode, inputs=[str(p) for p in (inputs or [self.input1, self.input2])],
                      windows=["1h", "24h"], limits=["1h=1.0", "24h=2.0"],
                      time_col="timestamp", mean_flag=1.5, baseline=23., min_coverage=0.95, max_gap_factor=3.0,
                      valid_range=None, keep_fault_values=False, with_humidity=True, same_room=False)
        config.update(kwargs)
        (out / "wg14_run.json").write_text(json.dumps(config), encoding="utf-8")
        process = subprocess.run(["java", "-Djava.awt.headless=true", "-cp", CLASSPATH,
                                  "WG14_Temperature_Analysis", "--run", sys.executable, str(out)],
                                 text=True, capture_output=True, timeout=90)
        log = (out / "run.log").read_text(encoding="utf-8")
        self.assertNotIn("Exception in thread", process.stderr)
        manifest = json.loads((out / "manifest.json").read_text()) if (out / "manifest.json").exists() else None
        return process.returncode, manifest, out, log

    def test_compare_matches_fixed_time_engine(self):
        code, manifest, out, log = self.run_plugin()
        self.assertEqual(code, 0, log)
        self.assertEqual(manifest["status"], "completed")
        actual = pd.read_csv(out / "all_groups_dT_summary.csv")
        frame, _ = engine.clean_readings(engine.load_wide([self.input1, self.input2]))
        expected, _ = engine.analyse(frame, ["1h", "24h"], 1.5, {"1h": 1., "24h": 2.})
        for column in ("sensor", "window", "n_samples", "n_windows", "dT_max_C", "compliant"):
            self.assertEqual(actual[column].tolist(), expected[column].tolist(), column)
        self.assertTrue((out / "all_groups_dT_overview.png").is_file())
        self.assertEqual(len(list(out.glob("*/*_dT_plot.png"))), 1)
        import shutil
        if shutil.which("pdftotext"):
            extracted = subprocess.check_output(["pdftotext", str(out / manifest["pdf_report"]), "-"], text=True)
            self.assertIn("Comparison overview", extracted)

    def test_pdf_report_and_severity(self):
        code, manifest, out, log = self.run_plugin(inputs=[self.input1],
            windows=["1h", "12h", "24h"], limits=["1h=0.15", "12h=1.5"],
            warning_fraction=0.75, valid_range=[5, 40],
            single_csv_position=dict(sensor_position="Microscope table", position_notes="10 cm above table"))
        self.assertEqual(code, 0, log)
        self.assertEqual(manifest["pdf_report"], "WG14_CH1A_Microscope_table_Report.pdf")
        self.assertTrue((out / manifest["jobs"][0]["output_directory"] / "CH1A_Microscope_table_dT_plot.png").is_file())
        self.assertFalse((out / "all_groups_dT_overview.png").exists())
        self.assertEqual(len(list(out.glob("*/*_dT_plot.png"))), 1)
        self.assertTrue((out / "all_groups_input_data_quality.csv").is_file())
        report = out / manifest["pdf_report"]
        data = report.read_bytes()
        self.assertTrue(data.startswith(b"%PDF-"))
        self.assertTrue(data.rstrip().endswith(b"%%EOF"))
        self.assertGreater(len(data), 10000)
        import re
        import shutil
        self.assertGreaterEqual(len(re.findall(rb"/Type\s*/Page\b", data)), 3)
        # Keep a synthetic validation report for PDF layout inspection.
        (ROOT / "build").mkdir(exist_ok=True)
        shutil.copy2(report, ROOT / "build" / "validation_report.pdf")
        if shutil.which("pdftotext"):
            extracted = subprocess.check_output(["pdftotext", str(report), "-"], text=True)
            self.assertNotIn("Comparison overview", extracted)
            self.assertNotIn("Fixed elapsed-time sliding windows | Development report", extracted)
            self.assertIn("CH1A", extracted)
            self.assertIn("Microscope table", extracted)
            self.assertIn("Detailed measurement figure", extracted)
            for label in ("Room temperature analysis", "Microscope table", "No limit supplied",
                          "Source data quality", "Reproducibility"):
                self.assertIn(label, extracted)
        rows = pd.read_csv(out / "all_groups_dT_summary.csv").set_index("window")
        self.assertEqual(rows.loc["1h", "severity"], "Medium")
        self.assertEqual(rows.loc["12h", "severity"], "Medium")
        self.assertEqual(rows.loc["24h", "severity"], "No limit supplied")
        for w in ["1h", "12h"]:
            r = rows.loc[w]
            self.assertEqual(r.n_windows_ok + r.n_windows_medium + r.n_windows_high, r.n_windows)
        self.assertTrue(pd.isna(rows.loc["24h", "n_windows_ok"]))

    def test_detailed_plot_selection(self):
        code, manifest, out, log = self.run_plugin(mode="per_file")
        self.assertEqual(code, 0, log)
        expected = sorted(p.relative_to(out).as_posix() for p in out.glob("*/*_dT_plot.png"))
        self.assertEqual(len(expected), 2)
        self.assertTrue((out / "all_groups_dT_overview.png").is_file())
        # Root overview, engine files and unrelated directories must not be opened.
        (out / "engine" / "fake_dT_plot.png").touch()
        (out / "fake_dT_plot.png").touch()
        (out / "unrelated").mkdir()
        (out / "unrelated" / "fake_dT_plot.png").touch()
        classes = self.folder / "harness"
        classes.mkdir()
        subprocess.run(["javac", "-cp", CLASSPATH, "-d", str(classes),
                        str(ROOT / "LauncherLifecycleCheck.java")], check=True,
                       capture_output=True, text=True, timeout=60)
        cp = os.pathsep.join([str(classes), CLASSPATH])
        def list_plots(directory):
            return subprocess.check_output(["java", "-Djava.awt.headless=true", "-cp", cp,
                                            "LauncherLifecycleCheck", "plots", str(directory)],
                                           text=True, timeout=30).splitlines()
        self.assertEqual(list_plots(out), expected)
        self.assertEqual(list_plots(self.folder / "empty output"), [])

    def test_single_csv_position(self):
        assignment = dict(sensor_position="Inside incubator", position_notes="Air near sample")
        code, manifest, out, log = self.run_plugin(inputs=[self.input1], single_csv_position=assignment)
        self.assertEqual(code, 0, log)
        self.assertEqual(manifest["configuration"]["single_csv_position"], assignment)
        summary = pd.read_csv(out / "all_groups_dT_summary.csv")
        self.assertTrue((summary.sensor_position == "Inside incubator").all())
        self.assertTrue((summary.position_notes == "Air near sample").all())
        meta = pd.read_csv(out / "all_groups_sensor_positions.csv")
        self.assertEqual(len(meta), 1)
        self.assertEqual(meta.iloc[0].source_files, str(self.input1.resolve()))
        expected, _ = engine.analyse(engine.load_wide([self.input1]), ["1h", "24h"], 1.5, {"1h": 1., "24h": 2.})
        for column in ("sensor", "window", "n_windows", "dT_max_C", "compliant"):
            self.assertEqual(summary[column].tolist(), expected[column].tolist(), column)
        code, manifest, out, log = self.run_plugin(single_csv_position=assignment)
        self.assertEqual(code, 1, log)
        self.assertIn("Single CSV position requires exactly one input", log)

    def test_sensor_positions_and_scan(self):
        import base64
        index = pd.date_range("2024", periods=301, freq="5min")
        first = self.folder / "wide A.csv"
        second = self.folder / "wide B.csv"
        pd.DataFrame({"timestamp": index, "A": 20 + np.arange(301)/100,
                      "B": 21 + np.arange(301)/100}).to_csv(first, index=False)
        pd.DataFrame({"timestamp": index, "A": 22 + np.arange(301)/100,
                      "C": 23 + np.arange(301)/100}).to_csv(second, index=False)
        scan = self.folder / "sensor scan"
        scan.mkdir()
        (scan / "wg14_run.json").write_text(json.dumps({
            "scan_sensors_only": True, "inputs": [str(first), str(second)],
            "mode": "compare", "time_col": "timestamp"
        }), encoding="utf-8")
        run = subprocess.run(["java", "-Djava.awt.headless=true", "-cp", CLASSPATH,
                              "WG14_Temperature_Analysis", "--run", sys.executable, str(scan)],
                             capture_output=True, text=True, timeout=90)
        self.assertEqual(run.returncode, 0, (scan / "run.log").read_text())
        records = [line.split("\t") for line in (scan / "available_sensors.txt").read_text().splitlines()]
        decoded = {base64.b64decode(r[2]).decode(): base64.b64decode(r[3]).decode() for r in records}
        self.assertEqual(set(decoded), {"A", "B", "A_2", "C"})
        self.assertEqual(decoded["A"], str(first.resolve()))
        self.assertEqual(decoded["A_2"], str(second.resolve()))
        assignments = [
            dict(group_number=1, sensor="A", sensor_position="Microscope table",
                 position_notes="10 cm above table"),
            dict(group_number=1, sensor="A_2", sensor_position="Inside incubator",
                 position_notes="Air near sample"),
        ]
        code, manifest, out, log = self.run_plugin(inputs=[first, second], sensor_positions=assignments,
                                                   with_humidity=False)
        self.assertEqual(code, 0, log)
        self.assertEqual(manifest["configuration"]["sensor_positions"], assignments)
        summary = pd.read_csv(out / "all_groups_dT_summary.csv")
        self.assertEqual(summary.loc[summary.sensor == "A", "sensor_position"].unique().tolist(), ["Microscope table"])
        self.assertEqual(summary.loc[summary.sensor == "A_2", "sensor_position"].unique().tolist(), ["Inside incubator"])
        self.assertEqual(summary.loc[summary.sensor == "B", "sensor_position"].unique().tolist(), ["Not specified"])
        metadata = pd.read_csv(out / "all_groups_sensor_positions.csv").set_index("sensor")
        self.assertEqual(metadata.loc["A_2", "source_files"], str(second.resolve()))
        self.assertEqual(metadata.loc["A", "position_notes"], "10 cm above table")
        reference, _ = engine.analyse(engine.load_wide([first, second]), ["1h", "24h"], 1.5, {"1h": 1., "24h": 2.})
        for column in ("sensor", "window", "n_windows", "dT_max_C", "compliant"):
            self.assertEqual(summary[column].tolist(), reference[column].tolist(), column)
        quality = pd.read_csv(out / "all_groups_window_quality.csv")
        self.assertTrue((quality.loc[quality.sensor == "A_2", "sensor_position"] == "Inside incubator").all())

    def test_sensor_positions_merged_and_per_file(self):
        code, manifest, out, log = self.run_plugin(mode="merge", sensor_positions=[
            dict(group_number=1, sensor="CH1A", sensor_position="Near laser module", position_notes="Adjacent air")
        ])
        self.assertEqual(code, 0, log)
        summary = pd.read_csv(out / "all_groups_dT_summary.csv")
        self.assertTrue((summary.sensor_position == "Near laser module").all())
        meta = pd.read_csv(out / "all_groups_sensor_positions.csv").iloc[0]
        self.assertIn(str(self.input1.resolve()), meta.source_files)
        self.assertIn(str(self.input2.resolve()), meta.source_files)
        code, manifest, out, log = self.run_plugin(mode="per_file", sensor_positions=[
            dict(group_number=1, sensor=self.input1.stem, sensor_position="Inside incubator", position_notes=""),
            dict(group_number=2, sensor=self.input2.stem, sensor_position="Outside incubator", position_notes="")
        ])
        self.assertEqual(code, 0, log)
        metadata = pd.read_csv(out / "all_groups_sensor_positions.csv").set_index("sensor")
        self.assertEqual(metadata.loc[self.input1.stem, "sensor_position"], "Inside incubator")
        self.assertEqual(metadata.loc[self.input2.stem, "sensor_position"], "Outside incubator")

    def test_all_grouping_modes(self):
        for mode, count in [("merge", 1), ("per_file", 2), ("by_room", 1)]:
            with self.subTest(mode=mode):
                code, manifest, out, log = self.run_plugin(mode=mode)
                self.assertEqual(code, 0, log)
                self.assertEqual(len(manifest["jobs"]), count)
                if mode in ("merge", "by_room"):
                    summary = pd.read_csv(out / "all_groups_dT_summary.csv")
                    self.assertTrue((summary.sensor == "CH1A").all())
                    self.assertTrue((summary.n_windows_dropped_gap > 0).all())

    def test_same_room_spread(self):
        second = fixture(self.folder / "sensor B.csv", offset=1)
        code, manifest, out, log = self.run_plugin(inputs=[self.input1, second], same_room=True)
        self.assertEqual(code, 0, log)
        spread_path = next(out.glob("*/inter_sensor_spread.csv"))
        spread = pd.read_csv(spread_path)
        np.testing.assert_allclose(spread.spread_C, 1)

    def test_failure_keeps_good_file(self):
        bad = self.folder / "bad.csv"
        bad.write_text("wrong,columns\n1,2\n")
        code, manifest, out, log = self.run_plugin(mode="per_file", inputs=[self.input1, bad])
        self.assertEqual(code, 2, log)
        self.assertEqual([job["status"] for job in manifest["jobs"]], ["ok", "failed"])
        self.assertTrue((out / "all_groups_dT_summary.csv").exists())

    def test_short_record_and_mixed_skips(self):
        short = fixture(self.folder / "short.csv", periods=6)
        code, manifest, out, log = self.run_plugin(inputs=[short])
        self.assertEqual(code, 3, log)
        self.assertEqual(manifest["status"], "no_valid_windows")
        code, manifest, out, log = self.run_plugin(mode="per_file", inputs=[self.input1, short])
        self.assertEqual(code, 4, log)
        self.assertEqual(manifest["status"], "completed_with_skips")

    def test_invalid_parameters(self):
        for change in [dict(windows=["0h"]), dict(limits=["12h=1"]), dict(valid_range=[40, 5]), dict(min_coverage=0), dict(max_gap_factor=0.5), dict(period_start='2024-02-30'), dict(period_start='2025-01-01', period_end='2024-01-01')]:
            with self.subTest(change=change):
                code, manifest, out, log = self.run_plugin(**change)
                self.assertEqual(code, 1, log)
                self.assertIn("ValueError", log)

    def test_period_formats(self):
        for start in ("2024-01-01", "01.01.2024", "1.1.2024", "  2024-1-1  "):
            for end in ("2024-01-01", "01.01.2024", "01.01.2024 24:00",
                        "2024-01-01 24:00:00"):
                lo, hi = engine.period_bounds(start, end)
                self.assertEqual(lo, pd.Timestamp("2024-01-01"))
                self.assertEqual(hi, pd.Timestamp("2024-01-01 23:59:59.999999999"))
        lo, hi = engine.period_bounds("2022/01/01 06:05", "2022/01/02 24:00")
        self.assertEqual(lo, pd.Timestamp("2022-01-01 06:05"))
        self.assertEqual(hi, pd.Timestamp("2022-01-02 23:59:59.999999999"))
        self.assertEqual(engine.period_bounds("2024.1.1", "2024.1.1.")[0], pd.Timestamp("2024-01-01"))
        lo, hi = engine.period_bounds("1.1.2024, 6:00", "2024-01-01T12:00:30")
        self.assertEqual(lo, pd.Timestamp("2024-01-01 06:00"))
        self.assertEqual(hi, pd.Timestamp("2024-01-01 12:00:30"))
        for bad in ("31.02.2024", "2024-01-01 24:01", "2024-01-01 12:60", "01/02/2024"):
            with self.assertRaisesRegex(ValueError, "Period end: invalid value"):
                engine.period_bounds("", bad)
        with self.assertRaisesRegex(ValueError, "Period start: invalid value"):
            engine.period_bounds("2024-01-01 24:00", "")
        code, manifest, out, log = self.run_plugin(inputs=[self.input1],
            windows=["1h"], limits=[], period_start="2024/01/01 06:00",
            period_end="2024/01/01 12:00", restrict_analysis=True)
        self.assertEqual(code, 0, log)
        self.assertEqual(pd.read_csv(out / "all_groups_dT_summary.csv").iloc[0].n_windows, 61)

    def test_quality_report_and_day_scan(self):
        path = self.folder / "quality.csv"
        index = pd.date_range("2024-01-01", periods=30, freq="5min")
        # Duplicate a timestamp, then return to the original sequence; remove
        # two consecutive observations, and add an invalid timestamp.
        rows = [(t.strftime("%Y/%m/%d %H:%M"), 20 + i/100) for i,t in enumerate(index)
                if i not in (15, 16)]
        rows.insert(10, (rows[5][0], 24))
        rows.append(("not a timestamp", 22))
        rows.append(("2024/01/03 00:00", 60))
        pd.DataFrame(rows, columns=["Time", "Temperature(C)"]).to_csv(path, index=False)
        code, manifest, out, log = self.run_plugin(inputs=[path], windows=["1h"], limits=[])
        self.assertEqual(code, 0, log)
        audit = pd.read_csv(out / "all_groups_input_data_quality.csv").iloc[0]
        self.assertEqual(audit.duplicate_timestamp_rows, 1)
        self.assertEqual(audit.backward_clock_steps, 1)
        self.assertEqual(audit.invalid_timestamps, 1)
        self.assertGreater(audit.irregular_intervals, 0)
        clean = pd.read_csv(out / "all_groups_reading_quality.csv").iloc[0]
        self.assertEqual(clean.removed_by_filter, 1)
        events = pd.read_csv(next(out.glob("*/input_quality_events.csv")))
        self.assertTrue({"duplicate_timestamp", "backward_clock_step", "invalid_timestamp",
                         "irregular_interval"}.issubset(set(events.event)))
        rejected = pd.read_csv(next(out.glob("*/rejected_windows.csv")))
        quality = pd.read_csv(out / "all_groups_window_quality.csv").iloc[0]
        self.assertEqual(len(rejected), quality.n_windows_invalid)
        self.assertGreater(len(rejected), 0)
        self.assertTrue((rejected.insufficient_coverage | rejected.excessive_gap).all())
        scan_dir = self.folder / "scan"
        scan_dir.mkdir()
        (scan_dir / "wg14_run.json").write_text(json.dumps({
            "scan_days_only": True, "inputs": [str(path)], "time_col": "timestamp"
        }), encoding="utf-8")
        run = subprocess.run(["java", "-Djava.awt.headless=true", "-cp", CLASSPATH,
                              "WG14_Temperature_Analysis", "--run", sys.executable, str(scan_dir)],
                             capture_output=True, text=True, timeout=90)
        self.assertEqual(run.returncode, 0, (scan_dir / "run.log").read_text())
        self.assertEqual((scan_dir / "available_days.txt").read_text().splitlines(),
                         ["2024-01-01", "2024-01-03"])

    def test_period_selection(self):
        # 6 hours at five-minute intervals = 73 samples; 61 one-hour windows.
        settings = dict(inputs=[self.input1], windows=["1h"], limits=["1h=1.0"],
                        period_start="2024-01-01 06:00", period_end="2024-01-01 12:00")
        code, manifest, out, log = self.run_plugin(**settings)
        self.assertEqual(code, 0, log)
        row = pd.read_csv(out / "all_groups_dT_summary.csv").iloc[0]
        self.assertEqual(row.n_windows, 289)
        self.assertEqual(row.analysis_scope, "full record")
        self.assertEqual(len(list(out.glob("*/*_dT_plot.png"))), 1)
        code, manifest, out, log = self.run_plugin(**settings, restrict_analysis=True)
        self.assertEqual(code, 0, log)
        row = pd.read_csv(out / "all_groups_dT_summary.csv").iloc[0]
        self.assertEqual(row.n_windows, 61)
        self.assertEqual(row.analysis_scope, "selected period")
        self.assertEqual(pd.Timestamp(row.span_start), pd.Timestamp("2024-01-01 06:00"))
        self.assertEqual(pd.Timestamp(row.span_end), pd.Timestamp("2024-01-01 12:00"))
        self.assertEqual(manifest["configuration"]["period_start"], settings["period_start"])

    def test_period_date_only_and_empty(self):
        code, manifest, out, log = self.run_plugin(inputs=[self.input1], windows=["1h"],
            limits=[], period_start="2024-01-01", period_end="2024-01-01", restrict_analysis=True)
        self.assertEqual(code, 0, log)
        row = pd.read_csv(out / "all_groups_dT_summary.csv").iloc[0]
        self.assertEqual(row.n_windows, 276)  # 288 readings, inclusive 13-point windows
        code, manifest, out, log = self.run_plugin(inputs=[self.input1], period_start="2030-01-01",
            restrict_analysis=True)
        self.assertEqual(code, 3, log)
        self.assertEqual(manifest["status"], "no_valid_windows")
        code, manifest, out, log = self.run_plugin(inputs=[self.input1], period_start="2030-01-01")
        self.assertEqual(code, 0, log)
        self.assertFalse(list(out.glob("*/*_dT_plot.png")))
        self.assertTrue((out / "all_groups_dT_summary.csv").exists())

    def test_period_same_room_spread(self):
        second = fixture(self.folder / "sensor B.csv", offset=1)
        code, manifest, out, log = self.run_plugin(inputs=[self.input1, second], same_room=True,
            windows=["1h"], limits=[], period_start="2024-01-01 06:00",
            period_end="2024-01-01 12:00", restrict_analysis=True)
        self.assertEqual(code, 0, log)
        spread = pd.read_csv(next(out.glob("*/inter_sensor_spread.csv")))
        self.assertEqual(len(spread), 73)
        np.testing.assert_allclose(spread.spread_C, 1)

    def test_wide_and_tidy_inputs(self):
        index = pd.date_range("2024", periods=301, freq="5min")
        wide = self.folder / "wide.csv"
        pd.DataFrame({"timestamp": index, "A": 20 + np.arange(301)/100,
                      "B": 21 + np.arange(301)/100}).to_csv(wide, index=False)
        tidy = self.folder / "tidy.csv"
        pd.DataFrame({"timestamp": list(index) * 2, "sensor_id": ["A"] * 301 + ["B"] * 301,
                      "temperature_C": list(20 + np.arange(301)/100) + list(21 + np.arange(301)/100)}).to_csv(tidy, index=False)
        for path in [wide, tidy]:
            with self.subTest(format=path.name):
                code, manifest, out, log = self.run_plugin(inputs=[path], with_humidity=False)
                self.assertEqual(code, 0, log)
                summary = pd.read_csv(out / "all_groups_dT_summary.csv")
                self.assertEqual(set(summary.sensor), {"A", "B"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
