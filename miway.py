"""MiWay GTFS-RT bus arrivals.

CLI:
    python miway.py
    python miway.py --stops 1055 1063 --limit 2
    python miway.py --json --limit 2

Import:
    from miway import get_two_way_arrivals, get_arrivals
    data = get_two_way_arrivals(limit=2)  # {stop_id: [arrival, ...]}
"""
import argparse
import json
import time

import requests
from google.transit import gtfs_realtime_pb2

GTFS_RT_URL = "https://www.miapp.ca/GTFS_RT/TripUpdate/TripUpdates.pb"

# Stop IDs at The Collegeway at Broad Hollow Gate (both directions)
STOPS = {
    "1055": "Southbound (to UTM / South Common)",
    "1063": "Northbound (to Meadowvale)",
}

INTERVAL_SECONDS = 3 * 60  # 3-minute refresh for dashboard

# Word cleanup hook: {old: new} applied to headsign/direction labels.
# Set value to "" to remove a word. Case-sensitive substring replace.
REPLACEMENTS = {}


def clean_text(text):
    """Apply REPLACEMENTS word cleanup (remove/replace words later)."""
    if not text:
        return ""
    for old, new in REPLACEMENTS.items():
        if old:
            text = text.replace(old, new)
    return " ".join(text.split())


def fetch_feed(url=GTFS_RT_URL, timeout=10):
    headers = {"User-Agent": "Mozilla/5.0"}
    response = requests.get(url, headers=headers, timeout=timeout)
    response.raise_for_status()
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(response.content)
    return feed


def get_arrivals(stops=None, limit=2, url=GTFS_RT_URL, timeout=10, now=None):
    """Return {stop_id: [ {route, headsign, stop_id, mins, time_str, delay}, ... ]}.

    Keeps the next `limit` upcoming buses per stop, sorted by arrival time.
    On network error returns {stop_id: []} (never raises).
    """
    stops = list(stops) if stops else list(STOPS)
    now = now if now is not None else time.time()
    try:
        feed = fetch_feed(url=url, timeout=timeout)
    except requests.exceptions.RequestException as e:
        print(f"MiWay network error: {e}")
        return {s: [] for s in stops}
    except Exception as e:
        print(f"MiWay feed error: {e}")
        return {s: [] for s in stops}

    buckets = {s: [] for s in stops}
    for entity in feed.entity:
        if not entity.HasField("trip_update"):
            continue
        tu = entity.trip_update
        route_id = getattr(tu.trip, "route_id", "")
        headsign = clean_text(getattr(tu.trip, "trip_headsign", "") or "")
        for stu in tu.stop_time_update:
            sid = str(stu.stop_id)
            if sid not in buckets:
                continue
            try:
                arr = stu.arrival.time
            except Exception:
                continue
            if not arr:
                continue
            mins = int((arr - now) / 60)
            if mins < 0:
                continue
            try:
                delay = int(stu.arrival.delay)
            except Exception:
                delay = 0
            buckets[sid].append({
                "route": str(route_id),
                "headsign": headsign,
                "stop_id": sid,
                "mins": mins,
                "arrival_epoch": int(arr),
                "time_str": time.strftime("%I:%M %p", time.localtime(arr)).lstrip("0"),
                "delay": delay,
            })

    for sid in buckets:
        buckets[sid].sort(key=lambda a: a["arrival_epoch"])
        buckets[sid] = buckets[sid][:limit]
    return buckets


def get_two_way_arrivals(limit=2, **kwargs):
    """Convenience: next `limit` buses for default stops 1055 + 1063."""
    return get_arrivals(stops=list(STOPS), limit=limit, **kwargs)


def print_arrivals(arrivals=None, limit=2, **kwargs):
    if arrivals is None:
        arrivals = get_arrivals(limit=limit, **kwargs)
    print("Upcoming arrivals at The Collegeway at Broad Hollow Gate (Both Directions):\n")
    any_buses = False
    for sid, buses in arrivals.items():
        label = STOPS.get(sid, sid)
        print(f"--- {sid} [{label}] ---")
        if not buses:
            print("  No upcoming buses.\n")
            continue
        any_buses = True
        for b in buses:
            head = f" {b['headsign']}" if b["headsign"] else ""
            print(f"  Route {b['route']}{head}")
            print(f"    Arrives: {b['time_str']} (in {b['mins']} mins) | Delay: {b['delay']}s")
        print()
    if not any_buses:
        print("No active buses heading to either stop right now.")


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="MiWay GTFS-RT arrivals.")
    p.add_argument("--stops", nargs="*", default=list(STOPS),
                   help="Stop IDs (default: 1055 1063).")
    p.add_argument("--limit", type=int, default=2,
                   help="Buses per stop (default: 2).")
    p.add_argument("--json", action="store_true", help="Output JSON.")
    p.add_argument("--url", default=GTFS_RT_URL, help="GTFS-RT feed URL.")
    p.add_argument("--timeout", type=int, default=10, help="HTTP timeout secs.")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    arrivals = get_arrivals(stops=args.stops, limit=args.limit,
                            url=args.url, timeout=args.timeout)
    if args.json:
        print(json.dumps(arrivals, indent=2))
    else:
        print_arrivals(arrivals)
    return arrivals


if __name__ == "__main__":
    main()
