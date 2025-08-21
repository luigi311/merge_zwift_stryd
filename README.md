# Zwift + Stryd FIT Merger

This script merges a **Zwift** activity file with a **Stryd** activity file into a single activity that contains:

- All of the Zwift data (GPS, HR, cadence, speed, distance, altitude, etc.)
- Plus the **Stryd power** stream

The merged activity is written as a **TCX** file, which most platforms (Strava, TrainingPeaks, GoldenCheetah, Intervals.icu, etc.) accept and interpret correctly as **running power**.

---

## Features
- Supports both **`.fit`** and compressed **`.fit.gz`** files (as exported from TrainingPeaks or other platforms).
- Aligns Stryd samples with Zwift records (default within ±1s).
- Preserves Zwift activity metadata (timestamps, positions, HR, cadence, speed, distance, altitude).
- Adds Stryd **watts** into the TCX `<Extensions>` block.
- Outputs a clean, standards-compliant TCX file.

---

## Requirements

Python 3.7+  
Dependencies:
- [fitdecode](https://pypi.org/project/fitdecode/)
- [lxml](https://pypi.org/project/lxml/)


---

## Usage

```bash
uv run merge_zwift_stryd.py \
    --zwift path/to/zwift.fit.gz \
    --stryd path/to/stryd.fit.gz \
    --out merged.tcx
```

### Options
* --zwift : Path to Zwift .fit or .fit.gz file
* --stryd : Path to Stryd .fit or .fit.gz file
* --out : Output filename (should end with .tcx)
* --align-sec : Max seconds allowed between Zwift and Stryd samples when matching (default 1.0)

---

## Example

```bash
uv run merge_zwift_stryd.py \
    --zwift Zwift_2025-08-20.fit.gz \
    --stryd Stryd_2025-08-20.fit.gz \
    --out Zwift_Stryd_Merged.tcx
```

```bash
✅ Wrote merged TCX with Stryd power to: Zwift_Stryd_Merged.tcx
Samples merged: 4021
Note: 17 samples had no nearby Stryd power (>1.0s apart).
```

## Why TCX instead of FIT?

Writing FIT files correctly requires the Garmin FIT SDK (handling message/definition structures).
This project outputs TCX, which is broadly supported and preserves all the essential data including power.

## Known Limitations

Power alignment depends on timestamps being reasonably in sync (Zwift vs. Stryd clocks).

If your Stryd file contains power only in developer fields, the script attempts to detect and copy it, but may miss unusual field names.

Distance in the TCX is written per-record from Zwift but not aggregated in the <Lap> summary (many tools recalculate anyway).
