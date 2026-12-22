"""Portable, automatically generated WG14 PDF report (Matplotlib only)."""
from pathlib import Path
import textwrap

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from wg14_engine import measurement_label, measurement_tag

NAVY = "#18354a"
TEAL = "#167984"
GREY = "#526371"
COLORS = {"OK": "#18734e", "Medium": "#9a6100", "High": "#b32b37",
          "No limit supplied": GREY, "Not assessable": GREY}


def value(v, default="Not available"):
    return default if v is None or (np.isscalar(v) and pd.isna(v)) or str(v) == "" else str(v)


def number(v, decimals=2):
    return "—" if v is None or pd.isna(v) else f"{float(v):,.{decimals}f}"


def read_table(path):
    if not path.is_file():
        return pd.DataFrame()
    try:
        return pd.read_csv(path, keep_default_na=False).replace("", np.nan)
    except pd.errors.EmptyDataError:
        return pd.DataFrame()


class TextPages:
    """Paginated A4 report with wrapped text, no dependence on system PDF tools."""
    def __init__(self, pdf, version):
        self.pdf, self.version, self.page = pdf, version, 0
        self.fig = None
        self.title = ""
        self.y = 0

    def start(self, title):
        self.flush()
        self.title = title
        self.fig = plt.figure(figsize=(8.27, 11.69), facecolor="white")
        self.page += 1
        self.fig.text(.075, .955, "QUAREP-LiMi  /  WG14", color=TEAL, fontsize=11, weight="bold")
        self.fig.text(.925, .955, "ROOM TEMPERATURE", color=GREY, fontsize=8, ha="right")
        self.fig.add_artist(plt.Line2D([.075, .925], [.937, .937], transform=self.fig.transFigure, color=TEAL, lw=1.5))
        self.fig.text(.075, .908, title, fontsize=19, weight="bold", color=NAVY, va="top")
        self.fig.text(.075, .045, f"WG14 {self.version}  |  Room temperature report", fontsize=8, color=GREY)
        self.fig.text(.925, .045, f"Text page {self.page}", ha="right", fontsize=8, color=GREY)
        self.y = .855

    def flush(self):
        if self.fig is not None:
            self.pdf.savefig(self.fig)
            plt.close(self.fig)
            self.fig = None

    def line(self, text, size=10, color=NAVY, bold=False, after=.007):
        # Conservative width and leading, including very long file names/notes.
        width = max(24, int(84 * 10 / size))
        lines = []
        for paragraph in str(text).split("\n"):
            lines.extend(textwrap.wrap(paragraph, width=width, break_long_words=True) or [""])
        for line in lines:
            if self.y < .09:
                self.start(self.title)
            self.fig.text(.075, self.y, line, fontsize=size, color=color, va="top",
                          weight="bold" if bold else "normal")
            self.y -= size * 1.42 / (11.69 * 72)
        self.y -= after

    def section(self, text):
        if self.y < .18:
            self.start(self.title)
        self.y -= .012
        self.line(text, size=12, color=TEAL, bold=True)


def figure_page(pdf, path, label):
    img = plt.imread(path)
    # Keep the original plot aspect and a large page to preserve readable axes.
    width = 12.0
    height = width * img.shape[0] / img.shape[1] + .65
    fig = plt.figure(figsize=(width, height), facecolor="white")
    fig.text(.04, 1 - .16/height, label, fontsize=11, color=NAVY, weight="bold", va="top")
    ax = fig.add_axes([.02, .10/height, .96, (height-.65)/height])
    ax.imshow(img)
    ax.axis("off")
    pdf.savefig(fig, dpi=150)
    plt.close(fig)


def create_report(out, manifest, combined):
    out = Path(out)
    config = manifest["configuration"]
    version = manifest["plugin_version"]
    warning = config["warning_fraction"]
    # Use the actual analysis sensor IDs and positions, even when no valid
    # windows were available. Keep the original file identities in the report.
    source = out / "all_groups_sensor_positions.csv"
    records = pd.read_csv(source, dtype=str, keep_default_na=False).to_dict("records") if source.is_file() else []
    if not records:
        records = [{"sensor": Path(item["path"]).stem,
                    **(config.get("single_csv_position") or {})} for item in manifest["inputs"]]
    labels = [measurement_label(item["sensor"], item, short_id=len(records) == 1) for item in records]
    heading = " | ".join(labels)
    path = out / f"WG14_{measurement_tag(labels)}_Report.pdf"
    temporary = path.with_suffix(".tmp.pdf")
    with PdfPages(temporary, metadata={"Title": f"WG14 Room Temperature Analysis Report | {heading}",
                  "Author": "QUAREP-LiMi WG14 analysis tool",
                  "Subject": "Room temperature stability and data quality"}) as pdf:
        doc = TextPages(pdf, version)
        doc.start("Room temperature analysis")
        doc.line(heading, size=12, color=TEAL, bold=True)
        doc.line(f"Run started (UTC): {manifest['started_utc']}")
        doc.line(f"Run status: {manifest['status']}  |  Groups: {len(manifest['jobs'])}")
        doc.section("Assessment at a glance")
        for category in ("OK", "Medium", "High", "No limit supplied", "Not assessable"):
            count = int((combined["severity"] == category).sum()) if "severity" in combined else 0
            doc.line(f"{category}: {count} sensor / duration combinations", color=COLORS[category], bold=True, after=.002)
        if combined.empty:
            doc.line("No summary rows were produced; no stability conclusion can be made.", bold=True)
        doc.section("Interpretation rules")
        doc.line(f"OK (small): DeltaT <= {warning*100:g}% of supplied limit L. Medium: above "
                 f"{warning*100:g}% of L and <= L. High: above L.")
        doc.line("The duration-level rating is the highest category observed among valid windows. "
                 "The warning fraction is a provisional screening setting, not a WG14 or manufacturer standard.")
        doc.line("Without an explicitly supplied limit for a duration, no category or compliance conclusion is assigned. "
                 "Invalid windows and unobserved periods are not evidence of stability.")
        doc.section("Analysis configuration")
        doc.line("Window durations: " + ", ".join(config["windows"]))
        doc.line("User-supplied limits (degrees C): " + (", ".join(config["limits"]) or "None"))
        doc.line(f"Minimum coverage: {config['min_coverage']*100:g}%  |  Maximum gap: {config['max_gap_factor']:g} inferred sample intervals")
        doc.line(f"Period bounds: {config.get('period_start') or 'record start'} to {config.get('period_end') or 'record end'}")
        doc.line("Statistics: " + ("selected period" if config.get("restrict_analysis") and
                 (config.get("period_start") or config.get("period_end")) else "full record") +
                 ". Detailed plots may display a narrower period.")
        doc.line("Reference plot baseline and tentative mean flag are not duration-specific limits.")
        doc.line("Temperature filter: " + value(config.get("valid_range")) +
                 f"; keep logger fault codes: {config.get('keep_fault_values', False)}")
        doc.section("Method and limitations")
        doc.line("DeltaT = maximum minus minimum observed temperature within a fixed elapsed-time window. "
                 "Only full-duration windows ending at observed timestamps and passing coverage/gap checks are used. "
                 "No interpolation. Overlapping windows are not independent replicates.")
        doc.line("Reference: Characterisation of room temperature, WG14 protocol v0.1. "
                 "This software report does not certify room or instrument compliance.")
        for job in manifest["jobs"]:
            group = job["group"]
            dest = out / job["output_directory"]
            doc.start("Measurement group")
            doc.line(group, size=14, bold=True)
            doc.line(f"Status: {job['status']}")
            if job.get("error"):
                doc.line(job["error"], color=COLORS["High"])
            for p in job["inputs"]:
                doc.line("Source: " + Path(p).name, after=.002)
            rows = combined[combined["group"] == group] if not combined.empty else pd.DataFrame()
            # A group name may occur more than once. Use explicit job output identity.
            if "output_directory" in rows:
                rows = rows[rows["output_directory"] == job["output_directory"]]
            if rows.empty:
                doc.line("No evaluable sensor/window results. Inspect the log and data quality files.", bold=True)
            for sensor, sub in rows.groupby("sensor", sort=False) if not rows.empty else []:
                r = sub.iloc[0]
                doc.section(f"Sensor: {sensor}")
                doc.line("Location: " + value(r.get("sensor_position"), "Not specified") +
                         "  |  " + value(r.get("position_notes"), "No additional details"))
                doc.line(f"Recorded span used: {value(r.get('span_start'))} to {value(r.get('span_end'))}")
                doc.line(f"Sampling interval: {value(r.get('sampling_step'))}; record coverage: "
                         f"{number(r.get('coverage_pct'), 1)}%; largest gap: {value(r.get('largest_gap'))}")
                for _, w in sub.iterrows():
                    category = value(w.get("severity"))
                    doc.line(f"{w['window']} window   |   {category}   |   Maximum DeltaT {number(w.get('dT_max_C'))} °C",
                             bold=True, color=COLORS.get(category, GREY), size=11)
                    doc.line(f"Mean {number(w.get('dT_mean_C'))} °C; P95 {number(w.get('dT_p95_C'))} °C; "
                             f"P99 {number(w.get('dT_p99_C'))} °C; limit {number(w.get('limit_C'))} °C; "
                             f"warning level {number(w.get('warning_level_C'))} °C", after=.002)
                    doc.line(f"Maximum window end: {value(w.get('dT_max_time'))}", after=.002)
                    doc.line(f"Valid {number(w.get('n_windows'),0)} / {number(w.get('n_windows_candidates'),0)}; "
                             f"invalid {number(w.get('n_windows_invalid'),0)} "
                             f"(coverage {number(w.get('n_windows_dropped_coverage'),0)}, "
                             f"gap {number(w.get('n_windows_dropped_gap'),0)}).", after=.002)
                    doc.line(f"Valid window counts: OK {number(w.get('n_windows_ok'),0)} | "
                             f"Medium {number(w.get('n_windows_medium'),0)} | High {number(w.get('n_windows_high'),0)}", after=.012)
            doc.section("Source data quality (full input files)")
            for _, r in read_table(dest / "input_data_quality.csv").iterrows():
                doc.line(Path(str(r.get("source_file", ""))).name +
                         (" / " + value(r.get("sensor_id"), "") if value(r.get("sensor_id"), "") else ""), bold=True)
                if value(r.get("audit_error"), ""):
                    doc.line(value(r.get("audit_error")), color=COLORS["High"])
                    continue
                doc.line(f"Parsed rows {number(r.get('parsed_rows'),0)}; unique timestamps {number(r.get('unique_timestamps'),0)}; "
                         f"duplicates {number(r.get('duplicate_timestamp_rows'),0)}; invalid timestamps {number(r.get('invalid_timestamps'),0)}; "
                         f"backward clock steps {number(r.get('backward_clock_steps'),0)}; irregular intervals {number(r.get('irregular_intervals'),0)}.")
                doc.line(f"Median interval {value(r.get('median_interval'))}; largest interval {value(r.get('largest_interval'))}.")
            doc.section("Reading exclusions (analysis scope)")
            for _, r in read_table(dest / "reading_quality.csv").iterrows():
                doc.line(f"{r.get('sensor')}: retained {number(r.get('retained_readings'),0)}; removed "
                         f"{number(r.get('removed_by_filter'),0)} (fault codes {number(r.get('fault_code_readings'),0)}, "
                         f"outside range {number(r.get('out_of_range_readings'),0)}).")
            doc.line("Gap/coverage rejection reasons and filter reasons can overlap. Backward timestamps may indicate "
                     "clock changes or out-of-order export. Review source data before interpretation.")
            doc.line("Full event and rejection records: input_quality_events.csv, rejected_windows.csv, "
                     "reading_quality.csv, window_quality.csv and sensor_positions.csv (where available).")
            spread = read_table(dest / "inter_sensor_spread.csv")
            if "spread_C" in spread and len(spread):
                doc.section("Same-room sensor spread (context)")
                doc.line(f"Maximum {number(spread.spread_C.max())} °C; mean {number(spread.spread_C.mean())} °C; "
                         f"{len(spread):,} time bins. No limit inferred.")
            doc.flush()
            for plot in sorted(dest.glob("*_dT_plot.png")):
                figure_page(pdf, plot, "Detailed measurement figure | " + group)
        overview = out / "all_groups_dT_overview.png"
        if len(manifest["inputs"]) > 1 and overview.is_file():
            figure_page(pdf, overview, "Comparison overview | All analysed groups")
        doc.start("Reproducibility")
        for key, v in manifest["versions"].items():
            doc.line(f"{key}: {v}")
        doc.line("Engine SHA-256: " + manifest["engine_sha256"])
        doc.line("Companion files: wg14_run.json (parameters), manifest.json (provenance), run.log "
                 "(execution), all_groups_dT_summary.csv and the data quality CSVs. "
                 "Original input files are not embedded.")
        doc.flush()
    temporary.replace(path)
    return path
