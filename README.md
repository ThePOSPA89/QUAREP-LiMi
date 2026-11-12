# QUAREP-LiMi — WG14 Fiji plugin

A Fiji / ImageJ menu plugin for the supplied WG14 sliding-window room-temperature
CSV analysis. It runs the original Python engine in external CPython, preserving
its calculations and plots.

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
settings, software versions, and logs. Vendor limits are supplied by the user;
no tolerance is assumed by default.

## Source and validation

Source is in [`WG14/Fiji-plugin`](WG14/Fiji-plugin). The supplied analysis engine
is bundled unchanged in the JAR. It uses count-based windows and the original
elapsed-span gap guard; consult the usage guide for method details.

Ten automated tests passed, with additional launcher lifecycle and sample-data
checks. Testing used headless Java-to-Python execution; interactive Fiji dialogs
still require a local smoke test. No real logger dataset was supplied for
scientific validation.

The analysis script was supplied by the repository owner. This software port
does not imply official QUAREP-LiMi endorsement or protocol certification.
