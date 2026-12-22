# WG14 Room Temperature Analysis for Fiji / ImageJ

Version 1.0.0. An ImageJ 1 menu plugin that runs your supplied WG14 temperature
CSV analysis in an external Python process. The original Python engine is bundled
byte for byte inside the JAR. Images and the active image are not inputs.

## Install

1. Copy `WG14_Temperature_Analysis.jar` into the `plugins` folder inside your Fiji
   installation (`Fiji.app/plugins/` on macOS). Remove an older copy of this JAR
   first if updating, then restart Fiji.
2. Prepare Python **3.10 or newer** with NumPy, **pandas 2.x**, and Matplotlib.
   An isolated environment is recommended. No packages are installed by the plugin.
3. Open **Plugins > WG14 > Room Temperature Analysis...**. In Settings, enter the
   full path to the Python executable from that environment. Enter the executable
   path alone, without surrounding quotes or command arguments.

For macOS / Linux, from a terminal in the unpacked source folder:

```sh
python3 -m venv wg14-env
wg14-env/bin/python -m pip install -r requirements.txt
```

Use the absolute path to `wg14-env/bin/python` in the plugin. GUI applications on
macOS may have a different PATH from your terminal, so a full path is preferable.

For Windows PowerShell, from the unpacked source folder:

```powershell
py -3 -m venv wg14-env
.\wg14-env\Scripts\python.exe -m pip install -r requirements.txt
```

Use the absolute path to `wg14-env\Scripts\python.exe` in the plugin. Activating
the environment in a terminal does not change an already-running Fiji process.
The installed runtime must satisfy the versions in `requirements.txt`; future
Python releases may require compatible package versions to become available.

## Run an analysis

Choose one of four modes:

| Mode | Meaning |
| --- | --- |
| Compare selected CSV files | Load files side by side, preserving each sensor's timestamps. |
| Merge selected files of ONE room | Stack single-sensor files chronologically into one continuous series. |
| Analyse every CSV in a folder separately | Run one analysis per file and combine summaries. |
| Group folder CSVs by room and merge years | Group filenames such as `2024CH1A.csv` and `2025CH1A.csv` into room `CH1A`, then merge each room's records. |

Folder discovery is nonrecursive. It excludes hidden files, `*_dT_summary.csv`,
and the four legacy summary filenames excluded by the original script. Keep
unrelated CSVs outside the selected input folder.

CSV formats match the supplied script:

* Logger: `Time,Temperature(C),Humidity(%)` (one file names one sensor).
* Wide: `timestamp,sensor_A,sensor_B,...`.
* Tidy: `timestamp,sensor_id,temperature_C`.

Use timestamps that pandas can parse consistently, preferably ISO 8601. Local
times have the original script's daylight-saving and duplicate-handling rules;
the plugin does not assign a timezone or change timestamp interpretation.

Defaults: windows `1h 12h 24h`, mean flag `1.5 C`,
plot baseline `23 C`, minimum coverage 95%, maximum gap 3 inferred sample steps. The mean flag is tentative. The plot's
baseline band is a visual reference, not a vendor compliance test.

**Optional period selection:** Enter a start and/or end as `YYYY-MM-DD`, `YYYY/MM/DD` or
`DD.MM.YYYY` or `YYYY.MM.DD.` (with optional trailing dot), optionally followed by `HH:MM[:SS]` (e.g. `31.07.2025 18:00`), using the same clock as the logger. An end date without
an explicit time (or with `24:00`) includes the whole day, excluding the next midnight. Leave both blank for the whole record.
By default only detailed temperature, DeltaT, humidity, worst-event and heatmap
plots are restricted; the summary CSV, overview chart and same-room spread use
the entire record. Only DeltaT windows fully inside the displayed period are
shown. Check **Restrict statistical analysis to selected period too** to use
only measurements in that period for all statistics and charts. The selected
bounds and analysis scope are saved in the run configuration and summary.
If no measurements fall in the display period, detailed plots are skipped;
if analysis is restricted, the group is reported as having no valid windows.

Limits are **blank by default**. To use your room's actual tolerance values,
enter, for example, `1h=1.0 24h=2.0`; these are examples, not prescribed limits.
Labels must exactly match a configured window label. Compliance tests the
unrounded maximum against its limit using `<=`; displayed summary values are
rounded by the original engine.

Humidity is optional plot context. Optional valid-range filtering and the
`-40 C` / `60 C` logger fault-code exclusion follow the original script. Select
“Keep logger fault values” if those endpoints are legitimate measurements for
your sensor. Excluded-reading counts are written to the log.

Enable same-room spread only in Compare mode when the sensors are co-located.
It saves `inter_sensor_spread.csv` and logs the maximum/mean. The original method
uses time bins with at least two measured sensors; it does not interpolate.

Select a parent output directory. The plugin creates a fresh `WG14_<date>_<time>_...`
directory for each run, preserving inputs and avoiding overwriting previous runs.
The progress dialog has a Cancel button. Cancellation can leave partial outputs;
`launcher_status.txt` records the cancellation, even if `manifest.json` is unfinished.

### Choose available recording days

Enable **Choose start/end days from selected CSV files** to open a second dialog
with start/end dropdowns containing only distinct days found in the selected CSV
files. The union of days is used across inputs; a day may be partially recorded.
Optional times refine the chosen days. Choosing no day preserves the manual
bound from Settings; selecting a day replaces that bound. Blank times include
the entire day. The scan is local, uses the analysis timestamp parser, and
does not upload input data.

### Data quality reports

Each group has the following CSV files, and the three summary reports are also
combined across groups:

* `input_data_quality.csv`: full-file audit before sorting and deduplication,
  including parsed rows, invalid timestamps, repeated timestamps, backward
  clock steps in acquisition order, inferred median interval and irregular intervals.
* `input_quality_events.csv`: timestamp and parsed-row details for those events;
  a backward step may indicate a clock change or out-of-order export, not proof
  of a logger reset. Any non-median interval is flagged, not necessarily invalid.
* `reading_quality.csv`: retained and excluded measurements by sensor and
  analysis scope, including logger fault and valid-range filters.
* `window_quality.csv`: candidate, valid and invalid window counts, with reasons.
* `rejected_windows.csv`: one row per invalid candidate window, with bounds,
  observed/expected counts, coverage and gap/coverage failure flags. Reasons
  may overlap. Incomplete windows at the start of the record are not candidates.

The reports do not silently correct the logger clock or change the established
fixed-time DeltaT calculation. Duplicate handling remains unchanged (first
retained timestamp for ordinary files; tidy input uses its existing pivot).
The input audit refers to full files even when statistical analysis is restricted.
The data quality summary opens in ImageJ at the end of the run if its optional checkbox is enabled.

### Temperature sensor positions

When one CSV is selected, choose **Sensor position (optional)** and enter
optional details directly in Settings. No extra sensor dialog is needed.
The selected position describes that file (shared by all channels if present).
For multiple CSVs, enable **Record temperature sensor positions (optional metadata)**
(enabled by default). After choosing files and the analysis settings, the local scanner
identifies the actual analysis series, including individual channels of wide or
tidy CSV files. The position dialog provides a dropdown for each sensor and an
optional free-text description (e.g. height, distance, exact device, air or
surface contact). Apply one position to all sensors if appropriate, or leave
positions as Not specified. Other (describe) requires a description.

For merged records a position describes the entire merged analysis series;
only merge files recorded at the same physical measurement location. If a
sensor was moved, analyse separate records rather than assign one misleading
position to a mixed record.

Positions are metadata only. They appear in `wg14_run.json`, `manifest.json`,
group and combined DeltaT summaries, reading/window quality summaries,
`sensor_positions.csv` and `all_groups_sensor_positions.csv` (including source
files), and temperature/DeltaT plot legends. They do not change calculations
or assume position-specific manufacturer limits. The categories are working
metadata suggestions, not approved WG14 protocol requirements.

### Automatic PDF report

Each completed run writes `WG14_<sensor>_<position>_Report.pdf` in the results
folder (no additional Python packages). It contains a screening summary,
analysis settings and scope, sensor positions and source files, statistics for
each window duration, data-quality audit, filtering and rejection counts,
detailed figures, comparison overview (multiple CSVs only) and reproducibility information. Reports are also
generated for runs with no valid windows or failed groups, where possible.
Enable **Open PDF report after analysis** to open the system PDF viewer.
The detailed Fiji figure still opens by default.

**Descriptive severity:** for each duration, supply its applicable limit L
in the existing Limits field. The default warning fraction is 80% of L;
change it using **PDF medium warning (% of supplied limit)**.

* OK (small): DeltaT <= warning fraction times L.
* Medium: warning fraction times L < DeltaT <= L.
* High: DeltaT > L.
* No limit supplied: no severity/compliance assigned.
* Not assessable: no valid windows.

The rating for a sensor and duration is the worst category among valid windows.
Counts are based on unrounded DeltaT values. They are also exported in the
summary CSV. This is a provisional screening convention, not a WG14 standard;
no vendor limit is inferred. Invalid windows are excluded, not considered OK.
The tentative mean flag and temperature plot reference band are not these limits.

## Results

* `all_groups_dT_summary.csv`: combined sensor/window summaries with group and
  source-file identities.
* `all_groups_dT_overview.png`: comparison chart, only for multiple CSVs when measured results exist. A single CSV has no comparison figure or comparison PDF page.
* One numbered subdirectory per group containing the original `*_dT_summary.csv`
  and `<sensor>_<position>_dT_plot.png`. For a single sensor named `2022CH1A`, the display ID is `CH1A`; the original name stays in the source metadata. Multi-sensor names include their identities and positions, shortened if necessary. Plots retain raw/envelope temperatures, window DeltaT,
  worst-event zoom, optional humidity, and the original conditional heatmap.
* `wg14_run.json`: selected files and analysis parameters; this can reproduce a run.
* `manifest.json`: file sizes and modification times, software versions, engine
  SHA-256, job outcomes, and UTC run timestamps.
* `run.log`: full analysis output and errors.
* `launcher_status.txt`: process exit status or cancellation.
* `engine/`: the bundled Python files actually executed for this run.

By default the detailed multi-panel analysis figure (`*_dT_plot.png`) opens
in ImageJ when analysis finishes, rather than the overview or tables. In batch
mode choose First plot (default), All plots, or Do not open. All plots remain
saved in their group directories. The combined summary, data quality report,
and overview can each be opened automatically via separate optional checkboxes. The overview checkbox is hidden for a single CSV.
A failed group does not stop other
groups. A group with no valid windows is reported explicitly; its compliance
cannot be determined. A group can contain both measurable and unmeasurable
sensor/window rows, so always inspect `n_windows` for individual rows.

## Fixed elapsed-time method (WG14 v0.1)

For each sensor, the analysis evaluates closed windows [end - duration, end]
ending at each observed timestamp, fully inside that sensor's recorded span.
The default durations are 1 h, 12 h and 24 h. The maximum minus minimum of
observed temperatures in each valid window gives DeltaT; its maximum across
valid windows is reported. No interpolation or extension of the duration.

The protocol recommends one-minute sampling. The median observed sampling
interval is inferred independently for each sensor to support other logger
cadences; this does not establish protocol conformity for those cadences.
The expected count is floor(duration / inferred interval) + 1, including
both endpoints when aligned. The provisional completeness threshold is
95% of the expected count and the maximum allowed internal or leading gap
is three inferred intervals. Both can be configured independently.
At least two readings are required. These defaults are for validation,
not approved WG14 requirements. Missing readings can hide excursions.

The CSV includes expected n_samples (not actual count), inferred sampling
step, candidate windows, valid windows, invalid windows, invalid percentage,
gap and coverage rejection counts (which may overlap), and the thresholds.
Candidate windows end at observed timestamps; missing endpoints are not
counted as candidate windows. Record-level coverage and largest gap remain
separate. No valid windows means no assessment. A within-limit result
applies only to valid windows, not unobserved periods.

Adjacent windows overlap and are not independent experimental replicates.
The revised method requires software and scientific validation. The downloadable JAR and source ZIP are rebuilt by the automated test workflow.

## Smoke test

Run Compare mode on `example_data/demo_room.csv`, set windows to `1h 24h` for this example, and
enter example limits `1h=1.0 24h=2.0`. The file has 577 readings at five-minute
intervals over 48 hours, with a linear temperature ramp from 20 to 22.88 C.
Expected results are:

| Window | Samples/window | Valid windows | DeltaT maximum | Example compliance |
| --- | ---: | ---: | ---: | --- |
| 1h | 13 | 565 | 0.06 C | within limit |
| 24h | 289 | 289 | 1.44 C | within limit |

Before using this for routine work, run one representative real CSV and inspect
sensor identities, timestamps, filtering counts, valid windows, and the plots.

## Source, rebuilding, and testing

The source ZIP contains the Java launcher, unchanged engine, bridge, requirements,
example CSV, and synthetic tests. Build using a JDK and the ImageJ `ij.jar` from
your Fiji installation:

```sh
python3 build.py /path/to/ij.jar
```

The output is `dist/WG14_Temperature_Analysis.jar`. No Maven, external Java
libraries, Python-to-Java bridge, or bundled Python interpreter is required.
The launcher emits Java 8 bytecode and uses Java 8 APIs. It was compiled and
tested on OpenJDK 21 against ImageJ 1.54p; older Java/Fiji installations were
not executed here.

To run the synthetic test suite with the same Python dependencies:

```sh
WG14_IJ_JAR=/path/to/ij.jar python3 test_plugin.py
```

For Windows, set `$env:WG14_IJ_JAR` first and run `python test_plugin.py`.
`VALIDATION.txt` records the checks executed for this release. They exercise
the packaged Java-to-Python path in headless mode. The interactive Fiji dialogs
and installation on your computer still need a local smoke test.

For automation, create a run directory containing `wg14_run.json` in the same
format as a GUI run, then execute:

```sh
java -Djava.awt.headless=true -cp "WG14_Temperature_Analysis.jar:/path/to/ij.jar" WG14_Temperature_Analysis --run /absolute/path/to/python /absolute/path/to/run_directory
```

On Windows, use `;` instead of `:` between classpath entries. Exit codes:
0 completed; 1 fatal/configuration error; 2 failed group(s); 3 no usable groups;
4 completed with some groups lacking valid windows; 130 cancelled.

The original analysis script was supplied by the user. No new license or claim
of publication/protocol certification is assigned to it by this package.
