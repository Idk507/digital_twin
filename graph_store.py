import re
from pathlib import Path

from rdflib import Graph, Literal, Namespace, RDF, RDFS, XSD

AQ = Namespace("http://example.org/aqi#")
ONTOLOGY_FILE = Path("ontology.ttl")
GRAPH_FILE = Path("data") / "graph.ttl"
SNAPSHOT_FILE = Path("data") / "graph_snapshot.ttl"

# Open-Meteo field name -> pollutant individual defined in ontology.ttl
POLLUTANT_MAP = {
    "pm2_5": AQ.PM2_5,
    "pm10": AQ.PM10,
    "ozone": AQ.O3,
    "nitrogen_dioxide": AQ.NO2,
    "sulphur_dioxide": AQ.SO2,
    "carbon_monoxide": AQ.CO,
}

# Per-pollutant AQI sub-index field -> pollutant (used to find the dominant one)
SUB_INDEX_MAP = {
    "us_aqi_pm2_5": AQ.PM2_5,
    "us_aqi_pm10": AQ.PM10,
    "us_aqi_ozone": AQ.O3,
    "us_aqi_nitrogen_dioxide": AQ.NO2,
    "us_aqi_sulphur_dioxide": AQ.SO2,
    "us_aqi_carbon_monoxide": AQ.CO,
}


def slug(text):
    """Make text safe to use inside a node name: 'New Delhi' -> 'New_Delhi'."""
    return re.sub(r"[^A-Za-z0-9]+", "_", str(text)).strip("_")


def key_for(reading):
    return f"{slug(reading['city'])}_{slug(reading['time'])}"


def reading_uri(reading):
    return AQ["Reading_" + key_for(reading)]


def new_graph():
    """Start a graph that already contains the ontology (the rulebook)."""
    g = Graph()
    g.bind("aq", AQ)
    g.parse(ONTOLOGY_FILE, format="turtle")
    return g


def category_for(g, aqi):
    """Find which AQICategory individual an AQI number falls into."""
    if aqi is None:
        return None
    if aqi > 500:
        return AQ.Hazardous
    for cat in g.subjects(RDF.type, AQ.AQICategory):
        low = int(g.value(cat, AQ.minAqi))
        high = int(g.value(cat, AQ.maxAqi))
        if low <= aqi <= high:
            return cat
    return None


def dominant_pollutant(reading):
    """The pollutant with the highest AQI sub-index, or None if unavailable."""
    best, best_value = None, None
    for field, pollutant in SUB_INDEX_MAP.items():
        value = reading.get(field)
        if value is not None and (best_value is None or value > best_value):
            best, best_value = pollutant, value
    return best


def add_city(g, name, lat, lon, state="", country=""):
    city = AQ["City_" + slug(name)]
    g.add((city, RDF.type, AQ.City))
    g.add((city, RDFS.label, Literal(name)))
    g.add((city, AQ.cityName, Literal(name)))
    g.add((city, AQ.latitude, Literal(str(lat), datatype=XSD.decimal)))
    g.add((city, AQ.longitude, Literal(str(lon), datatype=XSD.decimal)))
    if state:
        g.add((city, AQ.state, Literal(state)))
    if country:
        g.add((city, AQ.country, Literal(country)))
    return city


def add_reading(g, reading, state="", country=""):
    """Turn one dict from fetch_aqi.py into nodes and arrows."""
    city = add_city(g, reading["city"], reading["latitude"], reading["longitude"],
                    state, country)

    key = key_for(reading)
    r = reading_uri(reading)
    g.add((r, RDF.type, AQ.Reading))
    g.add((r, AQ.observedAt, Literal(reading["time"])))
    g.add((city, AQ.hasReading, r))

    if reading.get("us_aqi") is not None:
        aqi = int(reading["us_aqi"])
        g.add((r, AQ.aqiValue, Literal(aqi)))
        category = category_for(g, aqi)
        if category is not None:
            g.add((r, AQ.hasCategory, category))

    dominant = dominant_pollutant(reading)
    if dominant is not None:
        g.add((r, AQ.dominantPollutant, dominant))

    for field, pollutant in POLLUTANT_MAP.items():
        value = reading.get(field)
        if value is None:
            continue
        m = AQ[f"Measurement_{key}_{str(pollutant).split('#')[-1]}"]
        g.add((m, RDF.type, AQ.Measurement))
        g.add((m, AQ.ofPollutant, pollutant))
        g.add((m, AQ.concentration, Literal(str(value), datatype=XSD.decimal)))
        g.add((r, AQ.hasMeasurement, m))
    return r


def add_alert(g, reading, alert_type, message):
    """Record an alert: Alert --concernsCity--> City, Alert --basedOnReading--> Reading."""
    a = AQ[f"Alert_{key_for(reading)}_{slug(alert_type)}"]
    g.add((a, RDF.type, AQ.Alert))
    g.add((a, AQ.alertType, Literal(alert_type)))
    g.add((a, AQ.message, Literal(message)))
    g.add((a, AQ.concernsCity, AQ["City_" + slug(reading["city"])]))
    g.add((a, AQ.basedOnReading, reading_uri(reading)))
    return a


def save_graph(g, path=GRAPH_FILE):
    path.parent.mkdir(exist_ok=True)
    g.serialize(destination=str(path), format="turtle")


def show_summary(g):
    ns = {"aq": AQ, "rdfs": RDFS}
    print(f"\nGraph now has {len(g)} triples.\n")

    print("Cities ranked by AQI (City -> Reading -> Category):")
    q1 = """
    SELECT ?name ?aqi ?cat WHERE {
        ?city aq:cityName ?name ;
              aq:hasReading ?r .
        ?r aq:aqiValue ?aqi ;
           aq:hasCategory ?c .
        ?c rdfs:label ?cat .
    }
    ORDER BY DESC(?aqi)
    """
    for name, aqi, cat in g.query(q1, initNs=ns):
        print(f"  {str(name):<12} {int(aqi):>4}  {cat}")

    print("\nDominant pollutant (City -> Reading -> Pollutant):")
    q2 = """
    SELECT ?name ?pname WHERE {
        ?city aq:cityName ?name ;
              aq:hasReading ?r .
        ?r aq:dominantPollutant ?p .
        ?p rdfs:label ?pname .
    }
    ORDER BY ?name
    """
    rows = list(g.query(q2, initNs=ns))
    for name, pname in rows:
        print(f"  {str(name):<12} {pname}")
    if not rows:
        print("  (none: the API did not return sub-indices)")

    print("\nAlerts in the graph (Alert -> City):")
    q3 = """
    SELECT ?name ?msg WHERE {
        ?a a aq:Alert ;
           aq:concernsCity ?c ;
           aq:message ?msg .
        ?c aq:cityName ?name .
    }
    ORDER BY ?name
    """
    rows = list(g.query(q3, initNs=ns))
    for name, msg in rows:
        print(f"  {msg}")
    if not rows:
        print("  (none yet - alerts are created by stream.py)")


if __name__ == "__main__":
    from cities import load_watchlist
    from fetch_aqi import fetch_all_cities

    places = {c["city"]: c for c in load_watchlist()}
    g = new_graph()
    for reading in fetch_all_cities():
        info = places.get(reading["city"], {})
        add_reading(g, reading, info.get("state", ""), info.get("country", ""))

    # A one-off snapshot. stream.py owns data/graph.ttl, so we never overwrite it here.
    save_graph(g, SNAPSHOT_FILE)
    print("Saved snapshot to", SNAPSHOT_FILE)
    show_summary(g)