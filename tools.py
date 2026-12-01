import json

from rdflib import RDFS

import graph_store as gs

NS = {"aq": gs.AQ, "rdfs": RDFS}

# ---------------------------------------------------------------- graph access
_cache = {"mtime": None, "graph": None}


def get_graph():
    """Load the live graph that stream.py maintains. Reloads only when the file changes."""
    path = gs.GRAPH_FILE
    mtime = path.stat().st_mtime if path.exists() else None
    if _cache["graph"] is None or mtime != _cache["mtime"]:
        try:
            g = gs.new_graph()
            if path.exists():
                g.parse(path, format="turtle")
            _cache["graph"], _cache["mtime"] = g, mtime
        except Exception:
            # stream.py may be mid-write; keep using the previous copy if we have one
            if _cache["graph"] is None:
                raise
    return _cache["graph"]


Q_READINGS = """
SELECT ?r ?name ?time ?aqi ?cat ?guidance ?dom WHERE {
    ?city aq:cityName ?name ;
          aq:hasReading ?r .
    ?r aq:observedAt ?time ;
       aq:aqiValue ?aqi ;
       aq:hasCategory ?c .
    ?c rdfs:label ?cat ;
       aq:guidance ?guidance .
    OPTIONAL { ?r aq:dominantPollutant ?p . ?p rdfs:label ?dom . }
}
"""

Q_MEASUREMENTS = """
SELECT ?pname ?val ?unit WHERE {
    ?r aq:hasMeasurement ?m .
    ?m aq:ofPollutant ?p ;
       aq:concentration ?val .
    ?p rdfs:label ?pname ;
       aq:unit ?unit .
}
"""

Q_ALERTS = """
SELECT ?name ?type ?msg ?time WHERE {
    ?a a aq:Alert ;
       aq:concernsCity ?c ;
       aq:alertType ?type ;
       aq:message ?msg ;
       aq:basedOnReading ?r .
    ?c aq:cityName ?name .
    ?r aq:observedAt ?time .
}
"""


def _readings(g):
    out = []
    for r, name, time, aqi, cat, guidance, dom in g.query(Q_READINGS, initNs=NS):
        out.append({
            "uri": r, "city": str(name), "time": str(time), "aqi": int(aqi),
            "category": str(cat), "guidance": str(guidance),
            "dominant_pollutant": str(dom) if dom is not None else None,
        })
    return out


def _latest_by_city(readings):
    latest = {}
    for r in readings:
        key = r["city"].lower()
        if key not in latest or r["time"] > latest[key]["time"]:
            latest[key] = r
    return latest


def _not_found(city, latest):
    known = sorted(r["city"] for r in latest.values())
    return {"error": f"City '{city}' is not on the watchlist.", "known_cities": known}


def _public(r):
    return {k: v for k, v in r.items() if k not in ("uri", "guidance")}


# ----------------------------------------------------------------------- tools
def list_cities():
    latest = _latest_by_city(_readings(get_graph()))
    return {"cities": sorted(r["city"] for r in latest.values())}


def get_city_status(city):
    g = get_graph()
    latest = _latest_by_city(_readings(g))
    r = latest.get(str(city).strip().lower())
    if r is None:
        return _not_found(city, latest)
    measurements = {}
    for pname, val, unit in g.query(Q_MEASUREMENTS, initBindings={"r": r["uri"]}, initNs=NS):
        measurements[str(pname)] = {"value": float(val), "unit": str(unit)}
    result = _public(r)
    result["health_guidance"] = r["guidance"]
    result["measurements"] = measurements
    return result


def rank_cities(order="worst", limit=5):
    if order not in ("worst", "best"):
        return {"error": "order must be 'worst' or 'best'"}
    limit = max(1, min(int(limit), 20))
    latest = _latest_by_city(_readings(get_graph())).values()
    ranked = sorted(latest, key=lambda r: r["aqi"], reverse=(order == "worst"))
    return {"order": order, "cities": [_public(r) for r in ranked[:limit]]}


def get_city_history(city, limit=6):
    g = get_graph()
    readings = _readings(g)
    latest = _latest_by_city(readings)
    if str(city).strip().lower() not in latest:
        return _not_found(city, latest)
    mine = sorted((r for r in readings if r["city"].lower() == str(city).strip().lower()),
                  key=lambda r: r["time"])
    mine = mine[-max(1, min(int(limit), 24)):]
    return {
        "city": mine[0]["city"],
        "readings": [_public(r) for r in mine],
        "aqi_change_over_period": mine[-1]["aqi"] - mine[0]["aqi"],
    }


def get_recent_alerts(city=None, limit=10):
    limit = max(1, min(int(limit), 50))
    rows = []
    for name, type_, msg, time in get_graph().query(Q_ALERTS, initNs=NS):
        if city and str(name).lower() != str(city).strip().lower():
            continue
        rows.append({"city": str(name), "type": str(type_), "message": str(msg),
                     "observed_at": str(time)})
    rows.sort(key=lambda a: a["observed_at"], reverse=True)
    return {"alerts": rows[:limit]}


# --------------------------------------------- how the LLM learns about the tools
def _spec(name, description, properties=None, required=None):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties or {},
                       "required": required or []}}}


TOOL_SPECS = [
    _spec("list_cities", "List every city currently monitored."),
    _spec("get_city_status",
          "Latest air quality for one city: AQI, health category, dominant pollutant, "
          "pollutant concentrations and health guidance.",
          {"city": {"type": "string", "description": "City name, e.g. Delhi"}}, ["city"]),
    _spec("rank_cities",
          "Rank monitored cities by their latest AQI.",
          {"order": {"type": "string", "enum": ["worst", "best"]},
           "limit": {"type": "integer", "description": "How many cities (1-20)"}}),
    _spec("get_city_history",
          "Recent AQI readings for one city over time, to describe trends.",
          {"city": {"type": "string"},
           "limit": {"type": "integer", "description": "How many readings (1-24)"}}, ["city"]),
    _spec("get_recent_alerts",
          "Recent alerts raised when a city's air quality changed health category.",
          {"city": {"type": "string", "description": "Optional: only this city"},
           "limit": {"type": "integer"}}),
]

TOOL_FUNCTIONS = {
    "list_cities": list_cities,
    "get_city_status": get_city_status,
    "rank_cities": rank_cities,
    "get_city_history": get_city_history,
    "get_recent_alerts": get_recent_alerts,
}


def call_tool(name, arguments=None):
    """Run a tool by name. Always returns a JSON string, even on errors."""
    func = TOOL_FUNCTIONS.get(name)
    if func is None:
        return json.dumps({"error": f"Unknown tool '{name}'",
                           "available_tools": list(TOOL_FUNCTIONS)})
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except json.JSONDecodeError:
            return json.dumps({"error": "Arguments were not valid JSON"})
    try:
        result = func(**(arguments or {}))
    except TypeError as e:
        return json.dumps({"error": f"Bad arguments for {name}: {e}"})
    return json.dumps(result, default=str)


if __name__ == "__main__":
    demos = [
        ("list_cities", {}),
        ("get_city_status", {"city": "Delhi"}),
        ("rank_cities", {"order": "worst", "limit": 3}),
        ("get_city_history", {"city": "Delhi"}),
        ("get_recent_alerts", {}),
        ("get_city_status", {"city": "Atlantis"}),
        ("launch_missiles", {}),
    ]
    for name, args in demos:
        print(f"\n> {name}({args})")
        print(json.dumps(json.loads(call_tool(name, args)), indent=2))