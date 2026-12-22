# QUAREP-LiMi — WG14 Fiji plugin

A Fiji / ImageJ menu plugin for the supplied WG14 sliding-window room-temperature
CSV analysis. It runs the WG14 Python engine in external CPython using fixed elapsed-time
windows, with explicit missing-data quality checks.

## Download

- **[Download the ready-to-install Fiji plugin (.jar)](https://github.com/ThePOSPA89/QUAREP-LiMi/raw/refs/heads/main/downloads/WG14_Temperature_Analysis.jar)**
- [Download source code, documentation, and sample data (.zip)](https://github.com/ThePOSPA89/QUAREP-LiMi/raw/refs/heads/main/downloads/WG14_Fiji_Plugin_Source.zip)
- [Full installation and usage guide](WG14/Fiji-plugin/README.md)
- [Sample temperature CSV](WG14/Fiji-plugin/example_data/demo_room.csv)
- [Validation report](WG14/Fiji-plugin/VALIDATION.txt)
- [Download checksums](downloads/SHA256SUMS.txt)

## Install and run

1. Copy `WG14_Temperature_Analysis.jar` into your Fiji installation's `plugins`
   folder, then restart Fiji.
2. Use Python **3.10 or newer** with **NumPy, pandas 2.x, and Matplotlib**. From
   the unpacked source directory, install `requirements.txt` into your chosen
   Python environment. Fiji's bundled Jython cannot run these dependencies.
3. Open **Plugins > WG14 > Room Temperature Analysis...** and enter the full
   path to that environment's Python executable.
4. Select CSV inputs, choose settings, and select a parent results folder.
   The plugin creates a new output directory per run.

Modes: compare files side by side, merge one room's records, analyse each file
separately, or group yearly files by room. Outputs include summaries, plots,
settings, software versions, logs, and detailed data quality reports. Optional sensor position metadata records the physical measurement location for each analysis channel. Optional start/end dates restrict detailed
plots; a separate checkbox also restricts statistical analysis. Vendor limits are supplied by the user;
no tolerance is assumed by default.

## Source and validation

Source is in [`WG14/Fiji-plugin`](WG14/Fiji-plugin). The current analysis engine is bundled in the JAR. It uses fixed elapsed-time
windows (1 h, 12 h, 24 h by default), with configurable completeness and maximum
sampling-gap criteria. The initial 95% / three-sample-step defaults are
provisional and not WG14-approved thresholds; see the usage guide.

See the validation report for the automated numerical and headless Java/Python
checks of the current development build (1.4.1-dev). Testing used headless Java-to-Python execution; interactive Fiji dialogs
still require a local smoke test. No real logger dataset was supplied for
scientific validation.

The analysis script was supplied by the repository owner. This software port
does not imply official QUAREP-LiMi endorsement or protocol certification.
