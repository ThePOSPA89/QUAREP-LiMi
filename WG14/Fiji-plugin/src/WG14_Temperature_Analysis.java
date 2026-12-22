import ij.IJ;
import ij.Prefs;
import ij.gui.GenericDialog;
import ij.plugin.PlugIn;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.text.SimpleDateFormat;
import java.util.*;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import javax.swing.*;
import javax.swing.filechooser.FileNameExtensionFilter;

/** Fiji/ImageJ 1 plugin; numerical analysis executes in external CPython. */
public class WG14_Temperature_Analysis implements PlugIn {
    static final String TITLE = "WG14 Room Temperature Analysis";
    static final String[] MODES = {"Compare selected CSV files", "Merge selected files of ONE room",
        "Analyse every CSV in a folder separately", "Group folder CSVs by room and merge years"};
    static final String[] MODE_KEYS = {"compare", "merge", "per_file", "by_room"};
    static final String[] SENSOR_POSITIONS = {
        "Not specified", "Room ambient (reference location)", "Microscope table",
        "Microscope stage / sample vicinity", "Inside microscope enclosure",
        "Outside microscope enclosure", "Inside incubator", "Outside incubator",
        "Near laser module", "Near electronics / power supply", "Near computer / workstation",
        "Under microscope table", "Near HVAC supply vent", "Near HVAC return vent",
        "Near door / entrance", "Near window / exterior wall", "Other (describe)"
    };
    static final Set<String> LEGACY = new HashSet<String>(Arrays.asList(
        "window_delta_T_summary.csv", "sensor_window_delta_T_max.csv",
        "sliding_window_delta_T.csv", "temperature_humidity_correlation.csv"));

    public void run(String ignored) {
        try {
            GenericDialog first = new GenericDialog(TITLE);
            first.addMessage("Temperature CSV analysis using the supplied WG14 Python engine.\nRequires Python 3.10+ with NumPy, pandas 2.x and Matplotlib.");
            first.addChoice("Analysis mode", MODES, MODES[0]);
            first.showDialog();
            if (first.wasCanceled()) return;
            int mode = first.getNextChoiceIndex();
            List<File> inputs = chooseInputs(mode);
            if (inputs.isEmpty()) return;

            boolean singleCsv = inputs.size() == 1;
            GenericDialog settings = new GenericDialog(TITLE + " - Settings");
            settings.addStringField("Python executable", Prefs.get("wg14.python", IJ.isWindows() ? "python" : "python3"), 42);
            settings.addStringField("Window durations (space separated)", "1h 12h 24h", 30);
            settings.addStringField("Limits (optional; e.g. 1h=1.0 24h=2.0)", "", 30);
            settings.addStringField("Timestamp column", "timestamp", 24);
            settings.addStringField("Period start (optional)", "", 24);
            settings.addStringField("Period end (optional)", "", 24);
            settings.addCheckbox("Choose start/end days from selected CSV files", false);
            settings.addCheckbox("Restrict statistical analysis to selected period too", false);
            if (singleCsv) {
                settings.addChoice("Sensor position (optional)", SENSOR_POSITIONS, SENSOR_POSITIONS[0]);
                settings.addStringField("Position details (optional)", "", 32);
            } else {
                settings.addCheckbox("Record temperature sensor positions (optional metadata)", true);
            }
            settings.addNumericField("PDF medium warning (% of supplied limit)", 80.0, 1);
            settings.addNumericField("Mean flag threshold (C; tentative)", 1.5, 2);
            settings.addNumericField("Plot baseline (C)", 23.0, 2);
            settings.addNumericField("Minimum coverage (%, provisional)", 95.0, 1);
            settings.addNumericField("Maximum gap (sample steps, provisional)", 3.0, 2);
            settings.addStringField("Valid temperature range (optional; e.g. 5 40)", "", 20);
            settings.addCheckbox("Keep logger fault values (-40 and 60 C)", false);
            settings.addCheckbox("Include humidity plot when available", false);
            settings.addCheckbox("Sensors are co-located in ONE room (compare mode only)", false);
            settings.addChoice("Open detailed analysis plots in ImageJ",
                new String[]{"First plot (default)", "All plots", "Do not open"}, "First plot (default)");
            settings.addCheckbox("Open combined summary in ImageJ", false);
            settings.addCheckbox("Open data quality report in ImageJ", false);
            if (!singleCsv) settings.addCheckbox("Open overview chart in ImageJ", false);
            settings.addCheckbox("Open PDF report after analysis", false);
            settings.addMessage("Limits are supplied by you; no vendor tolerance is assumed.\nDates: YYYY-MM-DD, YYYY/MM/DD, DD.MM.YYYY or YYYY.MM.DD., optionally HH:MM[:SS].\nChoose CSV days to open a date picker after this dialog.\nBlank bounds use the full record; date-only end or 24:00 includes the whole day.\nBy default the period affects detailed plots only, not the summary. Comparison overview is available for multiple CSV files.\nFixed-time windows never extend beyond their nominal duration. Coverage/gap defaults are provisional.\nThe next dialog selects a parent folder for a NEW results directory.");
            settings.showDialog();
            if (settings.wasCanceled()) return;
            String python = settings.getNextString().trim();
            List<String> windows = tokens(settings.getNextString());
            List<String> limits = tokens(settings.getNextString());
            String timeCol = settings.getNextString().trim();
            String periodStart = settings.getNextString().trim(), periodEnd = settings.getNextString().trim();
            double warningFraction = settings.getNextNumber() / 100.0;
            double mean = settings.getNextNumber(), baseline = settings.getNextNumber();
            double coverage = settings.getNextNumber() / 100.0, maxGap = settings.getNextNumber();
            String singlePosition = singleCsv ? settings.getNextChoice() : "Not specified";
            String singleDetails = singleCsv ? settings.getNextString().trim() : "";
            List<String> range = tokens(settings.getNextString());
            boolean chooseDays = settings.getNextBoolean();
            boolean restrictAnalysis = settings.getNextBoolean();
            boolean recordPositions = !singleCsv && settings.getNextBoolean();
            boolean keepFaults = settings.getNextBoolean(), humidity = settings.getNextBoolean(), sameRoom = settings.getNextBoolean();
            int detailedPlotMode = settings.getNextChoiceIndex();
            boolean openSummary = settings.getNextBoolean(), openQuality = settings.getNextBoolean();
            boolean openChart = !singleCsv && settings.getNextBoolean();
            boolean openPdf = settings.getNextBoolean();
            if (python.isEmpty() || timeCol.isEmpty() || windows.isEmpty()) throw new IllegalArgumentException("Python executable, timestamp column and windows are required.");
            if (!Double.isFinite(warningFraction) || warningFraction <= 0 || warningFraction >= 1) throw new IllegalArgumentException("Warning percentage must be between 0 and 100 (exclusive).");
            if (!Double.isFinite(mean) || mean < 0 || !Double.isFinite(baseline) || !Double.isFinite(coverage) || coverage <= 0 || coverage > 1 || !Double.isFinite(maxGap) || maxGap < 1)
                throw new IllegalArgumentException("Enter finite settings; mean threshold >= 0, coverage > 0 and <= 100%, maximum gap >= 1 sample step.");
            if (range.size() != 0 && range.size() != 2) throw new IllegalArgumentException("Valid range must be blank or two numbers, e.g. 5 40.");
            List<Double> bounds = null;
            if (!range.isEmpty()) {
                double low = Double.parseDouble(range.get(0)), high = Double.parseDouble(range.get(1));
                if (!Double.isFinite(low) || !Double.isFinite(high) || low > high) throw new IllegalArgumentException("Invalid temperature range.");
                bounds = Arrays.asList(low, high);
            }
            if ("Other (describe)".equals(singlePosition) && singleDetails.isEmpty()) throw new IllegalArgumentException("Please describe the sensor position selected as Other.");
            if (sameRoom && mode != 0) throw new IllegalArgumentException("Same-room sensor spread is available in Compare mode. Merging files creates one continuous sensor record.");
            if (chooseDays) {
                String[] chosen = choosePeriodDays(python, timeCol, inputs, periodStart, periodEnd);
                if (chosen == null) return;
                periodStart = chosen[0]; periodEnd = chosen[1];
            }
            List<Map<String,Object>> sensorPositions = new ArrayList<Map<String,Object>>();
            if (recordPositions) {
                sensorPositions = chooseSensorPositions(python, timeCol, inputs, mode);
                if (sensorPositions == null) return;
            }
            File parent = chooseDirectory("Choose parent folder for WG14 results", inputs.get(0).getParentFile());
            if (parent == null) return;
            Path runDir = Files.createTempDirectory(parent.toPath(), "WG14_" + new SimpleDateFormat("yyyyMMdd_HHmmss").format(new Date()) + "_");
            Map<String,Object> config = new LinkedHashMap<String,Object>();
            List<String> paths = new ArrayList<String>();
            for (File file : inputs) paths.add(file.getCanonicalPath());
            config.put("mode", MODE_KEYS[mode]); config.put("inputs", paths);
            config.put("windows", windows); config.put("limits", limits); config.put("time_col", timeCol);
            config.put("sensor_positions", sensorPositions);
            if (singleCsv) {
                Map<String,Object> position = new LinkedHashMap<String,Object>();
                position.put("sensor_position", singlePosition);
                position.put("position_notes", singleDetails);
                config.put("single_csv_position", position);
            }
            config.put("period_start", periodStart); config.put("period_end", periodEnd); config.put("restrict_analysis", restrictAnalysis);
            config.put("warning_fraction", warningFraction);
            config.put("mean_flag", mean); config.put("baseline", baseline); config.put("min_coverage", coverage); config.put("max_gap_factor", maxGap);
            config.put("valid_range", bounds); config.put("keep_fault_values", keepFaults);
            config.put("with_humidity", humidity); config.put("same_room", sameRoom);
            Files.write(runDir.resolve("wg14_run.json"), json(config).getBytes(StandardCharsets.UTF_8));
            Prefs.set("wg14.python", python);
            launch(python, runDir, detailedPlotMode, openSummary, openQuality, openChart, openPdf);
        } catch (Exception ex) { IJ.error(TITLE, ex.getClass().getSimpleName() + ": " + ex.getMessage()); }
    }

    /** Discover actual analysis channels, including renamed duplicate channel IDs. */
    static List<Map<String,Object>> chooseSensorPositions(String python, String timeCol,
                                                         List<File> inputs, int mode) throws Exception {
        Path tmp = Files.createTempDirectory("wg14-sensors-");
        try {
            Map<String,Object> request = new LinkedHashMap<String,Object>();
            List<String> paths = new ArrayList<String>();
            for (File file : inputs) paths.add(file.getCanonicalPath());
            request.put("inputs", paths); request.put("time_col", timeCol);
            request.put("mode", MODE_KEYS[mode]); request.put("scan_sensors_only", true);
            Files.write(tmp.resolve("wg14_run.json"), json(request).getBytes(StandardCharsets.UTF_8));
            final JDialog progress = new JDialog(IJ.getInstance(), "Reading sensor channels", true);
            JPanel content = new JPanel(); content.setBorder(BorderFactory.createEmptyBorder(15,15,15,15));
            content.add(new JLabel("Identifying temperature sensors..."));
            final AtomicBoolean cancel = new AtomicBoolean(false);
            JButton stop = new JButton("Cancel");
            stop.addActionListener(e -> {cancel.set(true); stop.setEnabled(false);});
            content.add(stop);
            progress.setContentPane(content); progress.setDefaultCloseOperation(JDialog.DO_NOTHING_ON_CLOSE);
            progress.pack(); progress.setLocationRelativeTo(IJ.getInstance());
            SwingWorker<Integer,Void> worker = new SwingWorker<Integer,Void>() {
                protected Integer doInBackground() throws Exception {
                    return WG14_Temperature_Analysis.execute(python, tmp, cancel, false);
                }
                protected void done() { progress.dispose(); }
            };
            SwingUtilities.invokeLater(() -> worker.execute());
            progress.setVisible(true);
            int code = worker.get();
            if (code == 130) return null;
            Path list = tmp.resolve("available_sensors.txt");
            if (code != 0 || !Files.isRegularFile(list)) {
                String log = Files.exists(tmp.resolve("run.log")) ?
                    new String(Files.readAllBytes(tmp.resolve("run.log")), StandardCharsets.UTF_8) : "";
                IJ.showMessage(TITLE, "No temperature sensors could be identified. Continuing without position metadata.\n" + log);
                return new ArrayList<Map<String,Object>>();
            }
            List<Map<String,Object>> result = new ArrayList<Map<String,Object>>();
            List<JComboBox<String>> choices = new ArrayList<JComboBox<String>>();
            List<JTextField> notes = new ArrayList<JTextField>();
            JPanel rows = new JPanel(); rows.setLayout(new BoxLayout(rows, BoxLayout.Y_AXIS));
            for (String line : Files.readAllLines(list, StandardCharsets.UTF_8)) {
                String[] parts = line.split("\\t", -1);
                if (parts.length != 4) continue;
                String group = decodeSensorField(parts[1]), sensor = decodeSensorField(parts[2]);
                String sources = decodeSensorField(parts[3]);
                Map<String,Object> item = new LinkedHashMap<String,Object>();
                item.put("group_number", Integer.parseInt(parts[0])); item.put("sensor", sensor);
                result.add(item);
                JPanel row = new JPanel(); row.setLayout(new BoxLayout(row, BoxLayout.Y_AXIS));
                row.setBorder(BorderFactory.createEmptyBorder(5, 6, 8, 6));
                JLabel label = new JLabel("Group " + parts[0] + " / " + sensor + (group.equals(sensor) ? "" : " (" + group + ")"));
                label.setToolTipText(sources); row.add(label);
                String sourceLabel = sources.length() > 85 ? "..." + sources.substring(sources.length() - 82) : sources;
                JLabel source = new JLabel(sourceLabel); source.setToolTipText(sources); row.add(source);
                JComboBox<String> position = new JComboBox<String>(SENSOR_POSITIONS);
                position.setAlignmentX(0.0f); row.add(position); choices.add(position);
                JTextField detail = new JTextField(32);
                detail.setToolTipText("Optional: e.g. height above table, distance from microscope, air or surface contact, exact module.");
                JPanel noteRow = new JPanel(new java.awt.BorderLayout(5,0));
                noteRow.add(new JLabel("Details (optional):"), java.awt.BorderLayout.WEST);
                noteRow.add(detail, java.awt.BorderLayout.CENTER);
                noteRow.setAlignmentX(0.0f); row.add(noteRow); notes.add(detail);
                row.setAlignmentX(0.0f); rows.add(row);
            }
            if (result.isEmpty()) return result;
            JPanel dialog = new JPanel(new java.awt.BorderLayout(5,8));
            JPanel header = new JPanel(); header.setLayout(new BoxLayout(header, BoxLayout.Y_AXIS));
            header.add(new JLabel("Select the physical measurement location for each CSV / analysis record."));
            header.add(new JLabel("Optional metadata only; does not change calculation or limits."));
            if (mode == 1 || mode == 3)
                header.add(new JLabel("Merged files must describe the same physical measurement location."));
            JPanel bulk = new JPanel(new java.awt.FlowLayout(java.awt.FlowLayout.LEFT,0,0));
            JComboBox<String> all = new JComboBox<String>(SENSOR_POSITIONS);
            JButton apply = new JButton("Apply position to all");
            apply.addActionListener(e -> { for (JComboBox<String> box : choices) box.setSelectedItem(all.getSelectedItem()); });
            bulk.add(all); bulk.add(apply); header.add(bulk);
            dialog.add(header, java.awt.BorderLayout.NORTH);
            JScrollPane scroll = new JScrollPane(rows);
            scroll.setPreferredSize(new java.awt.Dimension(610, Math.min(440, Math.max(140, result.size() * 110))));
            dialog.add(scroll, java.awt.BorderLayout.CENTER);
            while (true) {
                if (JOptionPane.showConfirmDialog(IJ.getInstance(), dialog, TITLE + " - Sensor positions",
                        JOptionPane.OK_CANCEL_OPTION, JOptionPane.PLAIN_MESSAGE) != JOptionPane.OK_OPTION) return null;
                boolean missingDetail = false;
                for (int i = 0; i < result.size(); i++) {
                    String position = (String)choices.get(i).getSelectedItem();
                    String detail = notes.get(i).getText().trim();
                    if ("Other (describe)".equals(position) && detail.isEmpty()) missingDetail = true;
                    result.get(i).put("sensor_position", position);
                    result.get(i).put("position_notes", detail);
                }
                if (!missingDetail) return result;
                IJ.showMessage(TITLE, "Please describe each sensor position selected as Other.");
            }
        } finally {
            try (java.util.stream.Stream<Path> files = Files.walk(tmp)) {
                files.sorted(Comparator.reverseOrder()).forEach(p -> {try { Files.deleteIfExists(p); } catch (IOException ignored) {}});
            }
        }
    }

    static String decodeSensorField(String value) {
        return new String(Base64.getDecoder().decode(value), StandardCharsets.UTF_8);
    }

    /** Read actual calendar days with the bundled Python parser, not a second CSV parser. */
    static String[] choosePeriodDays(String python, String timeCol, List<File> inputs,
                                     String manualStart, String manualEnd) throws Exception {
        Path tmp = Files.createTempDirectory("wg14-days-");
        try {
            Map<String,Object> request = new LinkedHashMap<String,Object>();
            List<String> paths = new ArrayList<String>();
            for (File file : inputs) paths.add(file.getCanonicalPath());
            request.put("inputs", paths); request.put("time_col", timeCol); request.put("scan_days_only", true);
            Files.write(tmp.resolve("wg14_run.json"), json(request).getBytes(StandardCharsets.UTF_8));
            // Run on a worker; the modal status dialog keeps Swing responsive.
            final JDialog progress = new JDialog(IJ.getInstance(), "Reading CSV dates", true);
            JPanel content = new JPanel(); content.setBorder(BorderFactory.createEmptyBorder(15,15,15,15));
            content.add(new JLabel("Reading available recording days..."));
            progress.setContentPane(content); progress.setDefaultCloseOperation(JDialog.DO_NOTHING_ON_CLOSE);
            progress.pack(); progress.setLocationRelativeTo(IJ.getInstance());
            final AtomicBoolean cancel = new AtomicBoolean(false);
            JButton stop = new JButton("Cancel"); stop.addActionListener(e -> {cancel.set(true); stop.setEnabled(false);});
            content.add(stop); progress.pack();
            SwingWorker<Integer,Void> worker = new SwingWorker<Integer,Void>() {
                protected Integer doInBackground() throws Exception { return WG14_Temperature_Analysis.execute(python, tmp, cancel, false); }
                protected void done() { progress.dispose(); }
            };
            // Queue startup on the EDT so a fast result cannot dispose before show.
            SwingUtilities.invokeLater(() -> worker.execute());
            progress.setVisible(true);
            int code = worker.get();
            if (code == 130) return null;
            Path daysFile = tmp.resolve("available_days.txt");
            if (code != 0 || !Files.isRegularFile(daysFile)) {
                String log = Files.exists(tmp.resolve("run.log")) ?
                    new String(Files.readAllBytes(tmp.resolve("run.log")), StandardCharsets.UTF_8) : "";
                IJ.showMessage(TITLE, "No available days could be read. Use manual dates.\n" + log);
                return new String[]{manualStart, manualEnd};
            }
            List<String> days = Files.readAllLines(daysFile, StandardCharsets.UTF_8);
            days.removeIf(d -> !d.matches("\\d{4}-\\d{2}-\\d{2}"));
            days.add(0, "(Full record / manual date)");
            String[] options = days.toArray(new String[0]);
            GenericDialog picker = new GenericDialog(TITLE + " - Recording days");
            picker.addMessage("Available days across the selected CSV files (union, not every day is necessarily complete).");
            picker.addChoice("Start day", options, options[0]);
            picker.addChoice("End day", options, options[0]);
            picker.addStringField("Start time (optional HH:MM[:SS])", "", 12);
            picker.addStringField("End time (optional HH:MM[:SS])", "", 12);
            picker.addMessage("A selected day replaces its manual bound. Blank time means the whole day.\nUnselected days retain manual bounds from the previous dialog.");
            picker.showDialog();
            if (picker.wasCanceled()) return null;
            int lo = picker.getNextChoiceIndex(), hi = picker.getNextChoiceIndex();
            String startTime = picker.getNextString().trim(), endTime = picker.getNextString().trim();
            if ((lo == 0 && !startTime.isEmpty()) || (hi == 0 && !endTime.isEmpty()))
                throw new IllegalArgumentException("Select a day before entering a time in the day picker.");
            return new String[]{
                lo == 0 ? manualStart : options[lo] + (startTime.isEmpty() ? "" : " " + startTime),
                hi == 0 ? manualEnd : options[hi] + (endTime.isEmpty() ? "" : " " + endTime)
            };
        } finally {
            try (java.util.stream.Stream<Path> files = Files.walk(tmp)) {
                files.sorted(Comparator.reverseOrder()).forEach(p -> {try { Files.deleteIfExists(p); } catch (IOException ignored) {}});
            }
        }
    }

    static List<String> tokens(String input) {
        return input.trim().isEmpty() ? new ArrayList<String>() : Arrays.asList(input.trim().split("\\s+"));
    }

    static File chooseDirectory(String title, File start) {
        JFileChooser chooser = new JFileChooser(start);
        chooser.setDialogTitle(title); chooser.setFileSelectionMode(JFileChooser.DIRECTORIES_ONLY);
        return chooser.showOpenDialog(IJ.getInstance()) == JFileChooser.APPROVE_OPTION ? chooser.getSelectedFile() : null;
    }

    static List<File> chooseInputs(int mode) throws IOException {
        List<File> result = new ArrayList<File>();
        if (mode >= 2) {
            File dir = chooseDirectory("Choose folder of input CSV files (not recursive)", null);
            if (dir == null) return result;
            File[] files = dir.listFiles();
            if (files == null) throw new IOException("Cannot read directory: " + dir);
            Arrays.sort(files);
            for (File f : files) if (f.isFile() && f.getName().toLowerCase(Locale.ROOT).endsWith(".csv") && !f.getName().startsWith(".")
                && !f.getName().toLowerCase(Locale.ROOT).endsWith("_dt_summary.csv") && !LEGACY.contains(f.getName())) result.add(f);
        } else {
            JFileChooser chooser = new JFileChooser();
            chooser.setDialogTitle("Select temperature CSV file(s)"); chooser.setMultiSelectionEnabled(true);
            chooser.setFileFilter(new FileNameExtensionFilter("CSV files", "csv"));
            if (chooser.showOpenDialog(IJ.getInstance()) != JFileChooser.APPROVE_OPTION) return result;
            File[] selected = chooser.getSelectedFiles();
            if (selected.length == 0 && chooser.getSelectedFile() != null) selected = new File[]{chooser.getSelectedFile()};
            for (File f : selected) {
                if (!f.isFile() || !f.getName().toLowerCase(Locale.ROOT).endsWith(".csv")) throw new IOException("Not a CSV file: " + f);
                result.add(f);
            }
        }
        if (result.isEmpty()) throw new IOException("No input CSV files found.");
        return result;
    }

    /** Select only the detailed figures generated in this run's numbered group directories. */
    static List<Path> detailedPlots(Path runDir) throws IOException {
        List<Path> plots = new ArrayList<Path>();
        try (DirectoryStream<Path> groups = Files.newDirectoryStream(runDir)) {
            for (Path group : groups) {
                if (!Files.isDirectory(group, LinkOption.NOFOLLOW_LINKS) ||
                    !group.getFileName().toString().matches("[0-9]+_.+")) continue;
                try (DirectoryStream<Path> files = Files.newDirectoryStream(group, "*_dT_plot.png")) {
                    for (Path plot : files)
                        if (Files.isRegularFile(plot, LinkOption.NOFOLLOW_LINKS)) plots.add(plot);
                }
            }
        }
        Collections.sort(plots);
        return plots;
    }

    /** Report names include measurement identity; find only the completed report. */
    static List<Path> pdfReports(Path runDir) throws IOException {
        List<Path> reports = new ArrayList<Path>();
        try (DirectoryStream<Path> files = Files.newDirectoryStream(runDir, "WG14_*_Report.pdf")) {
            for (Path report : files)
                if (Files.isRegularFile(report, LinkOption.NOFOLLOW_LINKS)) reports.add(report);
        }
        Collections.sort(reports);
        return reports;
    }

    static void launch(final String python, final Path runDir, final int detailedPlotMode,
                       final boolean openSummary, final boolean openQuality, final boolean openChart, final boolean openPdf) {
        final AtomicBoolean cancel = new AtomicBoolean(false);
        final JDialog progress = new JDialog(IJ.getInstance(), TITLE, false);
        JPanel panel = new JPanel(); panel.setLayout(new BoxLayout(panel, BoxLayout.Y_AXIS));
        panel.setBorder(BorderFactory.createEmptyBorder(16,16,16,16));
        panel.add(new JLabel("Running WG14 analysis. Progress is shown in the ImageJ Log."));
        JButton button = new JButton("Cancel analysis");
        button.addActionListener(e -> { cancel.set(true); button.setEnabled(false); button.setText("Cancelling..."); });
        panel.add(Box.createVerticalStrut(12)); panel.add(button);
        progress.setContentPane(panel); progress.setDefaultCloseOperation(JDialog.DO_NOTHING_ON_CLOSE);
        progress.pack(); progress.setLocationRelativeTo(IJ.getInstance()); progress.setVisible(true);
        new SwingWorker<Integer,Void>() {
            protected Integer doInBackground() throws Exception {
                IJ.log("WG14 results: " + runDir);
                return WG14_Temperature_Analysis.execute(python, runDir, cancel, true);
            }
            protected void done() {
                progress.dispose();
                try {
                    int code = get();
                    if (code == 130) { IJ.showMessage(TITLE, "Analysis cancelled. Partial results and run.log are in:\n" + runDir); return; }
                    String status = code == 0 ? "Analysis completed." : code == 2 ? "One or more groups failed. Review manifest.json and run.log." :
                        code == 3 ? "No valid analysis windows. Review record lengths, sampling intervals and gaps." :
                        code == 4 ? "Analysis completed with groups that have no valid windows. Review manifest.json." :
                        "Analysis failed (exit " + code + "). Check Python 3.10+ and dependencies; review run.log.";
                    if (code != 0) IJ.showMessage(TITLE, status + "\nResults: " + runDir);
                    else IJ.showStatus(status);
                    IJ.log(status + "\nResults: " + runDir);
                    if (openSummary && Files.exists(runDir.resolve("all_groups_dT_summary.csv"))) IJ.open(runDir.resolve("all_groups_dT_summary.csv").toString());
                    if (openQuality && Files.exists(runDir.resolve("all_groups_input_data_quality.csv"))) IJ.open(runDir.resolve("all_groups_input_data_quality.csv").toString());
                    if (openChart && Files.exists(runDir.resolve("all_groups_dT_overview.png"))) IJ.open(runDir.resolve("all_groups_dT_overview.png").toString());
                    if (openPdf) {
                        try {
                            List<Path> reports = pdfReports(runDir);
                            if (reports.size() == 1) java.awt.Desktop.getDesktop().open(reports.get(0).toFile());
                            else IJ.log("PDF report not uniquely identified. Review the results directory.");
                        } catch (Exception ex) { IJ.log("PDF saved; could not open the system PDF viewer: " + ex.getMessage()); }
                    }
                    // Open the detailed temperature/DeltaT figure last, so it remains in front.
                    if (detailedPlotMode != 2) {
                        List<Path> plots = detailedPlots(runDir);
                        if (plots.isEmpty()) IJ.log("No detailed analysis plot was generated for the selected period.");
                        else {
                            int count = detailedPlotMode == 0 ? 1 : plots.size();
                            for (int i = 0; i < count; i++) IJ.open(plots.get(i).toString());
                            if (count < plots.size()) IJ.log("Opened the first detailed plot; all " + plots.size() + " plots are saved in the results folders.");
                        }
                    }
                } catch (Exception ex) { IJ.error(TITLE, "Could not complete analysis or open results: " + ex.getMessage() + "\nLog/results: " + runDir); }
            }
        }.execute();
    }

    /** Shared by the GUI and headless integration checks; no shell is invoked. */
    static int execute(String python, Path runDir, AtomicBoolean cancelled, boolean logToImageJ) throws Exception {
        Path engineDir = Files.createDirectories(runDir.resolve("engine"));
        for (String name : Arrays.asList("wg14_engine.py", "wg14_bridge.py", "wg14_report.py")) {
            try (InputStream stream = WG14_Temperature_Analysis.class.getResourceAsStream("/" + name)) {
                if (stream == null) throw new IOException("Missing bundled resource: " + name);
                Files.copy(stream, engineDir.resolve(name), StandardCopyOption.REPLACE_EXISTING);
            }
        }
        ProcessBuilder builder = new ProcessBuilder(python, "-u", engineDir.resolve("wg14_bridge.py").toString(), runDir.resolve("wg14_run.json").toString());
        builder.directory(runDir.toFile()); builder.redirectErrorStream(true);
        builder.environment().put("MPLBACKEND", "Agg");
        builder.environment().put("MPLCONFIGDIR", Files.createDirectories(runDir.resolve(".matplotlib")).toString());
        builder.environment().put("PYTHONIOENCODING", "utf-8");
        builder.environment().put("PYTHONUTF8", "1");
        // Fiji can set these for its embedded Python, which must not leak into CPython.
        builder.environment().remove("PYTHONHOME"); builder.environment().remove("PYTHONPATH");
        builder.redirectOutput(runDir.resolve("run.log").toFile());
        Files.write(runDir.resolve("launcher_status.txt"), "running\n".getBytes(StandardCharsets.UTF_8));
        Process process;
        try { process = builder.start(); }
        catch (IOException ex) {
            Files.write(runDir.resolve("run.log"), ("Could not start Python executable: " + python + "\n" + ex + "\n").getBytes(StandardCharsets.UTF_8));
            Files.write(runDir.resolve("launcher_status.txt"), "start_failed\n".getBytes(StandardCharsets.UTF_8));
            throw ex;
        }
        int code;
        try (BufferedReader log = Files.newBufferedReader(runDir.resolve("run.log"), StandardCharsets.UTF_8)) {
            while (true) {
                if (logToImageJ) { String line; while ((line = log.readLine()) != null) IJ.log(line); }
                if (cancelled.get()) {
                    process.destroy();
                    if (!process.waitFor(3, TimeUnit.SECONDS)) { process.destroyForcibly(); process.waitFor(); }
                    code = 130; break;
                }
                if (process.waitFor(250, TimeUnit.MILLISECONDS)) {
                    if (logToImageJ) { String line; while ((line = log.readLine()) != null) IJ.log(line); }
                    code = process.exitValue(); break;
                }
            }
        } finally { if (process.isAlive()) process.destroyForcibly(); }
        Files.write(runDir.resolve("launcher_status.txt"), (code == 130 ? "cancelled\n" : "exit_code=" + code + "\n").getBytes(StandardCharsets.UTF_8));
        return code;
    }

    static String json(Object value) {
        if (value == null) return "null";
        if (value instanceof String) {
            StringBuilder result = new StringBuilder("\"");
            for (char c : ((String)value).toCharArray()) {
                if (c == '"' || c == '\\') result.append('\\').append(c);
                else if (c < 32) result.append(String.format("\\u%04x", (int)c)); else result.append(c);
            }
            return result.append('"').toString();
        }
        if (value instanceof Map) {
            List<String> parts = new ArrayList<String>();
            for (Map.Entry<?,?> entry : ((Map<?,?>)value).entrySet()) parts.add(json(entry.getKey().toString()) + ":" + json(entry.getValue()));
            return "{" + String.join(",", parts) + "}";
        }
        if (value instanceof Collection) {
            List<String> parts = new ArrayList<String>();
            for (Object item : (Collection<?>)value) parts.add(json(item));
            return "[" + String.join(",", parts) + "]";
        }
        return value.toString();
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 3 || !args[0].equals("--run")) {
            System.err.println("Usage: java -cp WG14_Temperature_Analysis.jar:ij.jar WG14_Temperature_Analysis --run /path/to/python /path/to/run_directory");
            System.exit(64);
        }
        System.exit(execute(args[1], Paths.get(args[2]).toAbsolutePath(), new AtomicBoolean(false), false));
    }
}
