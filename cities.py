import json
import sys
from pathlib import Path

import requests

import config

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
WATCHLIST_FILE = Path("data") / "watchlist.json"


def geocode(name):
    """Turn a city name into coordinates. Returns None if nothing matches."""
    r = requests.get(GEOCODING_URL, params={"name": name, "count": 1}, timeout=30)
    r.raise_for_status()
    results = r.json().get("results")
    if not results:
        return None
    top = results[0]
    return {
        "city": top["name"],
        "state": top.get("admin1", ""),
        "country": top.get("country", ""),
        "latitude": top["latitude"],
        "longitude": top["longitude"],
    }


def save_watchlist(cities):
    WATCHLIST_FILE.parent.mkdir(exist_ok=True)
    WATCHLIST_FILE.write_text(json.dumps(cities, indent=2), encoding="utf-8")


def load_watchlist():
    """Read the watchlist. On the very first run, seed it from config.CITIES."""
    if not WATCHLIST_FILE.exists():
        seed = [
            {"city": name, "state": "", "country": "India",
             "latitude": lat, "longitude": lon}
            for name, (lat, lon) in config.CITIES.items()
        ]
        save_watchlist(seed)
        return seed
    return json.loads(WATCHLIST_FILE.read_text(encoding="utf-8"))


def add_city(name):
    found = geocode(name)
    if found is None:
        print(f"No place found for '{name}'.")
        return None
    cities = load_watchlist()
    for c in cities:
        if c["city"].lower() == found["city"].lower() and c["country"] == found["country"]:
            print(f"{found['city']} is already on the watchlist.")
            return found
    cities.append(found)
    save_watchlist(cities)
    print(f"Added {found['city']}, {found['state']}, {found['country']} "
          f"({found['latitude']}, {found['longitude']})")
    return found


def remove_city(name):
    cities = load_watchlist()
    kept = [c for c in cities if c["city"].lower() != name.lower()]
    if len(kept) == len(cities):
        print(f"'{name}' is not on the watchlist.")
        return
    save_watchlist(kept)
    print(f"Removed {name}.")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else "list"
    argument = " ".join(sys.argv[2:])

    if command == "add" and argument:
        add_city(argument)
    elif command == "remove" and argument:
        remove_city(argument)
    else:
        for c in load_watchlist():
            print(f"{c['city']:<14} {c['state']:<18} {c['country']:<14} "
                  f"{c['latitude']}, {c['longitude']}")