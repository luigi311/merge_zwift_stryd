#!/usr/bin/env python3
"""
Merge a Zwift FIT activity with a Stryd FIT activity, producing a single TCX
that contains all of the Zwift info plus Stryd power.
"""

import argparse
from datetime import datetime, timezone, timedelta
from collections import OrderedDict

import gzip
import io
import fitdecode
from lxml import etree


def read_fit_records(path):
    """
    Read a FIT file or FIT.GZ file and return a list of per-record dicts with keys:
      timestamp (UTC datetime), lat (deg), lon (deg), alt (m), hr (bpm),
      cad (rpm), speed (m/s), power (W) if present, distance (m) if present
    Also returns some session-level data if available.
    """
    # --- open transparently whether .fit or .fit.gz ---
    if path.endswith(".gz"):
        with gzip.open(path, "rb") as f:
            data = f.read()
        stream = io.BytesIO(data)
    else:
        stream = path  # fitdecode accepts filename directly

    records = []
    session_info = {}
    tz_utc = timezone.utc

    def semicircles_to_deg(v):
        if v is None:
            return None
        return v * 180.0 / (2**31)

    with fitdecode.FitReader(stream) as fr:
        for frame in fr:
            if isinstance(frame, fitdecode.records.FitDataMessage):
                name = frame.name

                # Collect session-level metadata if present
                if name == "session":
                    # start_time and total_elapsed_time can be useful
                    st = frame.get_value("start_time")
                    if isinstance(st, datetime):
                        session_info["start_time"] = st.astimezone(tz_utc)
                    elif st is not None:
                        # convert to datetime (fitdecode may already give datetime)
                        session_info["start_time"] = st
                    total_elapsed = frame.get_value("total_elapsed_time")
                    if total_elapsed is not None:
                        session_info["total_elapsed_time_s"] = float(total_elapsed)

                    sport = frame.get_value("sport")
                    if sport is not None:
                        session_info["sport"] = sport

                # Extract per-sample record data
                if name == "record":
                    d = {}
                    ts = frame.get_value("timestamp")
                    if isinstance(ts, datetime):
                        d["timestamp"] = ts.astimezone(tz_utc)
                    else:
                        d["timestamp"] = ts

                    d["lat"] = semicircles_to_deg(frame.get_value("position_lat"))
                    d["lon"] = semicircles_to_deg(frame.get_value("position_long"))
                    d["alt"] = frame.get_value("altitude")
                    d["hr"] = frame.get_value("heart_rate")
                    d["cad"] = frame.get_value("cadence")
                    d["speed"] = frame.get_value("speed")
                    d["distance"] = frame.get_value("distance")

                    # Standard power field (many Stryd files include this)
                    d["power"] = frame.get_value("power")

                    # If power is missing, check developer fields (some devices put Stryd power there)
                    if d["power"] is None:
                        for f in frame.fields:
                            try:
                                # Developer fields come through as FitField objects with .name and .value
                                if hasattr(f, "name") and f.name:
                                    lname = f.name.lower()
                                    if "power" in lname or "watts" in lname:
                                        val = getattr(f, "value", None)
                                        if isinstance(val, (int, float)):
                                            d["power"] = int(val)
                                            break
                            except Exception:
                                pass

                    # Keep only if timestamp present
                    if d.get("timestamp") is not None:
                        records.append(d)

    # Sort by time, just in case
    records.sort(key=lambda r: r["timestamp"])
    return records, session_info


def build_time_index(records):
    """Return OrderedDict mapping timestamp -> record for quick nearest-neighbor search."""
    return OrderedDict((r["timestamp"], r) for r in records)


def nearest_timestamp(ts, keys_sorted, max_delta=timedelta(seconds=1)):
    """
    Given a timestamp and a sorted list of timestamps, find the nearest within max_delta.
    Returns the matching timestamp or None.
    """
    # Binary search
    import bisect
    idx = bisect.bisect_left(keys_sorted, ts)
    candidates = []
    if idx < len(keys_sorted):
        candidates.append(keys_sorted[idx])
    if idx > 0:
        candidates.append(keys_sorted[idx - 1])
    best = None
    best_dt = None
    for c in candidates:
        dt = abs(c - ts)
        if dt <= max_delta and (best_dt is None or dt < best_dt):
            best_dt = dt
            best = c
    return best


def merge_into(zwift_records, stryd_records, types: list[str] = ["power"], max_align_sec=1.0):
    """
    For each Zwift record, copy in the Stryd power from the nearest Stryd record
    within max_align_sec seconds (default 1s). Returns merged list of records.
    """
    merged = []
    stryd_idx = build_time_index(stryd_records)
    stryd_keys = list(stryd_idx.keys())
    max_delta = timedelta(seconds=max_align_sec)

    # Split types if they are given as a single comma-separated string
    if len(types) == 1 and ',' in types[0]:
        types = [t.strip() for t in types[0].split(',') if t.strip()]


    for zr in zwift_records:
        out = dict(zr)  # copy
        ts = zr["timestamp"]
        match_ts = nearest_timestamp(ts, stryd_keys, max_delta)
        if match_ts is not None:
            # Copy over desired fields from Stryd record
            for field in types:
                v = stryd_idx[match_ts].get(field)
                if v is not None:
                    out[field] = v

        # If Stryd had no nearby sample, keep Zwift value (if any)
        merged.append(out)
    return merged


def write_tcx(records, out_path, activity_start=None):
    """
    Write merged records to a TCX file.
    We put position, altitude, HR, cadence, speed, distance, and power where available.
    """
    # TCX schema basics
    NSMAP = {
        None: "http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2",
        "xsi": "http://www.w3.org/2001/XMLSchema-instance",
    }
    tcx = etree.Element("TrainingCenterDatabase", nsmap=NSMAP)
    activities = etree.SubElement(tcx, "Activities")
    activity = etree.SubElement(activities, "Activity")
    activity.set("Sport", "Running")

    # Activity ID is the start time
    start_time = activity_start or (records[0]["timestamp"] if records else datetime.now(timezone.utc))
    etree.SubElement(activity, "Id").text = start_time.replace(tzinfo=timezone.utc).isoformat()

    lap = etree.SubElement(activity, "Lap")
    lap.set("StartTime", start_time.replace(tzinfo=timezone.utc).isoformat())
    etree.SubElement(lap, "TotalTimeSeconds").text = (
        f"{(records[-1]['timestamp'] - records[0]['timestamp']).total_seconds():.1f}"
        if len(records) >= 2 else "0.0"
    )
    # Distance will be recomputed from samples if present; placeholder 0—some tools recalc anyway.
    etree.SubElement(lap, "DistanceMeters").text = "0.0"
    etree.SubElement(lap, "Intensity").text = "Active"
    etree.SubElement(lap, "TriggerMethod").text = "Manual"

    track = etree.SubElement(lap, "Track")

    for r in records:
        tp = etree.SubElement(track, "Trackpoint")
        etree.SubElement(tp, "Time").text = r["timestamp"].replace(tzinfo=timezone.utc).isoformat()

        if r.get("lat") is not None and r.get("lon") is not None:
            pos = etree.SubElement(tp, "Position")
            etree.SubElement(pos, "LatitudeDegrees").text = f"{r['lat']:.7f}"
            etree.SubElement(pos, "LongitudeDegrees").text = f"{r['lon']:.7f}"

        if r.get("alt") is not None:
            etree.SubElement(tp, "AltitudeMeters").text = f"{float(r['alt']):.2f}"

        if r.get("distance") is not None:
            etree.SubElement(tp, "DistanceMeters").text = f"{float(r['distance']):.2f}"

        # Extensions: speed & power
        ext = etree.SubElement(tp, "Extensions")
        tpx = etree.SubElement(ext, "{http://www.garmin.com/xmlschemas/ActivityExtension/v2}TPX")
        if r.get("speed") is not None:
            etree.SubElement(tpx, "{http://www.garmin.com/xmlschemas/ActivityExtension/v2}Speed").text = f"{float(r['speed']):.3f}"

        if r.get("power") is not None:
            etree.SubElement(tpx, "{http://www.garmin.com/xmlschemas/ActivityExtension/v2}Watts").text = str(int(r["power"]))

        if r.get("hr") is not None:
            hrb = etree.SubElement(tp, "HeartRateBpm")
            etree.SubElement(hrb, "Value").text = str(int(r["hr"]))

        if r.get("cad") is not None:
            etree.SubElement(tp, "Cadence").text = str(int(r["cad"]))

    # Pretty print & write
    xml_bytes = etree.tostring(
        tcx, xml_declaration=True, encoding="UTF-8", pretty_print=True
    )
    with open(out_path, "wb") as f:
        f.write(xml_bytes)


def main():
    ap = argparse.ArgumentParser(description="Merge Zwift FIT with Stryd FIT into single TCX including Stryd power.")
    ap.add_argument("--zwift", required=True, help="Path to Zwift .fit file")
    ap.add_argument("--stryd", required=True, help="Path to Stryd .fit file")
    ap.add_argument("--out", required=True, help="Output TCX path (e.g., merged.tcx)")
    ap.add_argument("--align-sec", type=float, default=1.0, help="Max seconds between samples when matching (default 1.0)")
    ap.add_argument("--fields", nargs="+", default=["power"], help="Fields to copy from Stryd (default: power)")
    args = ap.parse_args()

    zwift_records, zwift_session = read_fit_records(args.zwift)
    stryd_records, _ = read_fit_records(args.stryd)

    if not zwift_records:
        raise SystemExit("No records found in Zwift FIT.")
    if not stryd_records:
        print("Warning: No records found in Stryd FIT; output will just mirror Zwift.")

    merged = merge_into(zwift_records, stryd_records, types = args.fields, max_align_sec=args.align_sec)

    # Use Zwift session start time if available, else first record time
    start_time = zwift_session.get("start_time", merged[0]["timestamp"])
    write_tcx(merged, args.out, activity_start=start_time)

    print(f"✅ Wrote merged TCX with Stryd power to: {args.out}")
    print(f"Samples merged: {len(merged)}")
    missing_power = sum(1 for r in merged if r.get('power') is None)
    if missing_power:
        print(f"Note: {missing_power} samples had no nearby Stryd power (>{args.align_sec}s apart).")


if __name__ == "__main__":
    main()
