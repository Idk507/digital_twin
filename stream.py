import json
import sys
import time
from datetime import datetime
from pathlib import Path

from rdflib import RDF, RDFS

import graph_store as gs
from fetch_aqi import fetch_all_cities

POLL_SECONDS = int(sys.argv[1]) if len(sys.argv) > 1 else 300
EVENTS_FILE = Path("data") / "events.jsonl"


def category_label(g, aqi):
    """Ask the ontology which health band this AQI falls into."""
    cat = gs.category_for(g, aqi)
    return str(g.value(cat, RDFS.label)) if cat else "Unknown"


def category_severity(g, aqi):
    """Ask the ontology how severe that band is (1 = Good ... 6 = Hazardous)."""
    cat = gs.category_for(g, aqi)
    return int(g.value(cat, gs.AQ.severity)) if cat else 0


def detect_events(g, prev, new):
    """Compare the previous reading of a city with the new one."""
    city = new["city"]
    events = []

    if prev is None:
        events.append(("FIRST_READING",
                       f"{city}: AQI {new['us_aqi']} ({category_label(g, new['us_aqi'])})"))
        return events

    if new["time"] != prev["time"]:
        delta = (new["us_aqi"] or 0) - (prev["us_aqi"] or 0)
        events.append(("NEW_DATA",
                       f"{city}: AQI {prev['us_aqi']} -> {new['us_aqi']} ({delta:+d})"))

    old_sev = category_severity(g, prev["us_aqi"])
    new_sev = category_severity(g, new["us_aqi"])
    if old_sev != new_sev:
        direction = "worsened" if new_sev > old_sev else "improved"
        events.append(("CATEGORY_CHANGE",
                       f"{city}: {category_label(g, prev['us_aqi'])} -> "
                       f"{category_label(g, new['us_aqi'])} ({direction})"))

    return events


def emit(event_type, message, reading):
    event = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "type": event_type,
        "message": message,
        "reading": reading,
    }
    print(f"[{event['ts']}] {event_type:<16} {message}")
    EVENTS_FILE.parent.mkdir(exist_ok=True)
    with open(EVENTS_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(event) + "\n")


def process(g, last, readings):
    """Handle one polling round: detect events, update the graph, save if it grew.
    Returns the list of events so other code (the orchestrator) can react to them."""
    triples_before = len(g)
    events_out = []
    for reading in readings:
        city = reading["city"]
        events = detect_events(g, last.get(city), reading)
        gs.add_reading(g, reading, reading.get("state", ""), reading.get("country", ""))
        for event_type, message in events:
            emit(event_type, message, reading)
            if event_type == "CATEGORY_CHANGE":
                gs.add_alert(g, reading, event_type, message)
            events_out.append({"type": event_type, "message": message, "reading": reading})
        last[city] = reading
    if len(g) != triples_before:
        gs.save_graph(g)
    return events_out


def main():
    EVENTS_FILE.parent.mkdir(exist_ok=True)
    g = gs.new_graph()
    if gs.GRAPH_FILE.exists():
        g.parse(gs.GRAPH_FILE, format="turtle")
        print(f"Loaded existing graph: {len(g)} triples")
    last = {}
    print(f"Streaming started. Polling every {POLL_SECONDS}s. Press Ctrl+C to stop.\n")

    while True:
        readings = fetch_all_cities()
        events = process(g, last, readings)
        now = datetime.now().strftime("%H:%M:%S")
        alerts = len(list(g.subjects(RDF.type, gs.AQ.Alert)))
        print(f"[{now}] checked {len(readings)} cities, {len(events)} events, "
              f"graph: {len(g)} triples, {alerts} alerts")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
