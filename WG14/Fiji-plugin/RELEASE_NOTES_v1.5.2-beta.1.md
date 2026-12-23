# WG14 Room Temperature Analysis – Fiji Plugin

First public beta release for community testing and protocol validation.

This Fiji/ImageJ plugin supports room-temperature characterisation using sliding-window temperature variation (ΔT), data quality assessment and automated reporting. It is intended for microscopy facility staff and researchers evaluating the WG14 method.

## Features

- Fixed elapsed-time ΔT analysis with configurable window durations (default: 1 h, 12 h and 24 h).
- Single-file and multi-file analysis, optional date-range selection, and sensor position metadata.
- Data quality checks for duplicate timestamps, backward clock steps, irregular sampling, excluded readings and invalid windows.
- Detailed PNG figures, CSV summaries, and an automated PDF report including user-defined OK / Medium / High screening categories.
- Recorded analysis configuration, software versions and source-file provenance.

## Installation

1. Download `WG14_Temperature_Analysis.jar`, copy it into the Fiji `plugins` folder and restart Fiji.
2. Prepare an external CPython environment (Python 3.10 or newer). Install the dependencies listed in `requirements.txt` from `WG14_Fiji_Plugin_Source.zip` using that environment.
3. In Fiji, choose **Plugins > WG14 > Room Temperature Analysis...**, select the CSV file and enter the full path to the Python executable when prompted.
4. Configure the analysis and choose a parent output folder.

See the [installation and usage guide](https://github.com/ThePOSPA89/QUAREP-LiMi/blob/92500d7a0223ad9a399defc78eb2fe95617ead3c/WG14/Fiji-plugin/README.md).

## Test dataset: 2022CH1A.CSV

A real logger export is provided unchanged for testing. It contains 4,882 records acquired from 1–18 January 2022, at a nominal five-minute interval, with temperature and humidity-related measurements. The original data include duplicate timestamps, a backward clock step and an irregular sampling interval. These features are retained from the original logger export; this is not corrected reference data.

For a full-record software check, select 1 h, 12 h and 24 h windows, 95% minimum coverage and a maximum gap of three inferred sampling intervals. Leave the optional valid-temperature range blank and keep the default fault-value handling. Example limits: `1h=1.0 12h=3.0 24h=5.0`; warning fraction: 80% of the limit. These limits are illustrative only.

| Window | Maximum ΔT | Valid windows | Invalid candidates | Example assessment |
| --- | ---: | ---: | ---: | --- |
| 1 h | 1.60 °C | 4,833 | 12 | High |
| 12 h | 4.70 °C | 4,713 | 0 | High |
| 24 h | 4.70 °C | 4,569 | 0 | Medium |

The full-input data quality report should identify 25 duplicate timestamp rows, one backward clock step and one irregular interval. The test file's original sensor location is not established by its contents. Choose a position for software testing only, or leave it unspecified.

## Validation status and limitations

This pre-release distributes the tested 1.5.2-dev build without changing its binary contents (internal version remains 1.5.2-dev). All 25 automated numerical and headless Java/Python tests passed. The bundled Python engine was also exercised on the supplied test CSV. Cross-platform interactive GUI testing and independent scientific validation are still required.

The coverage and gap settings and the warning fraction are provisional screening conventions. No manufacturer or WG14-approved tolerance is assumed. The software does not certify compliance; the five-minute example dataset is also not a demonstration of conformity with the protocol's recommended one-minute sampling interval.

## Feedback

Please report software issues via [GitHub Issues](https://github.com/ThePOSPA89/QUAREP-LiMi/issues). Include your Fiji and Python versions, operating system, analysis settings and a non-confidential example dataset or relevant log if possible.

## Release assets

- `WG14_Temperature_Analysis.jar` — tested plugin
- `WG14_Fiji_Plugin_Source.zip` — source, documentation and synthetic example data
- `VALIDATION.txt` — automated software test results
- `SHA256SUMS.txt` — checksums for the other four assets
- `2022CH1A.CSV` — real logger test dataset
