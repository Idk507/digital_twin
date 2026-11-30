import json
from datetime import datetime
from pathlib import Path

import requests

import config
from cities import load_watchlist

# Raw concentrations
POLLUTANTS = [
    "us_aqi", "pm2_5", "pm10", "ozone",
    "nitrogen_dioxide", "sulphur_dioxide", "carbon_monoxide",
]

# Per-pollutant AQI sub-indices (comparable across pollutants, unlike raw values)
SUB_INDICES = [
    "us_aqi_pm2_5", "us_aqi_pm10", "us_aqi_ozone",
    "us_aqi_nitrogen_dioxide", "us_aqi_sulphur_dioxide", "us_aqi_carbon_monoxide",
]


def _request(place, fields):
    params = {
        "latitude": place["latitude"],
        "longitude": place["longitude"],
        "current": ",".join(fields),
        "timezone": "auto",
    }
    r = requests.get(config.AQI_API_URL, params=params, timeout=30)
    r.raise_for_status()
    return r.json()["current"]


def fetch_city_aqi(place):
    """Fetch current air quality for one watchlist entry (a dict from cities.py)."""
    try:
        current = _request(place, POLLUTANTS + SUB_INDICES)
    except requests.HTTPError:
        # If the API rejects a sub-index name, still get the basic data
        current = _request(place, POLLUTANTS)

    reading = {
        "city": place["city"],
        "state": place.get("state", ""),
        "country": place.get("country", ""),
        "latitude": place["latitude"],
        "longitude": place["longitude"],
        "time": current["time"],
    }
    for field in POLLUTANTS + SUB_INDICES:
        reading[field] = current.get(field)
    return reading


def fetch_all_cities():
    """Fetch every city on the watchlist. The list is re-read on every call."""
    readings = []
    for place in load_watchlist():
        try:
            readings.append(fetch_city_aqi(place))
        except Exception as e:
            print(f"Could not fetch {place['city']}: {e}")
    return readings


if __name__ == "__main__":
    readings = fetch_all_cities()

    print(f"{'City':<12}{'US AQI':>8}{'PM2.5':>8}{'PM10':>8}{'O3':>8}{'NO2':>8}  Time")
    for r in readings:
        print(f"{r['city']:<12}{r['us_aqi']:>8}{r['pm2_5']:>8}{r['pm10']:>8}"
              f"{r['ozone']:>8}{r['nitrogen_dioxide']:>8}  {r['time']}")

    out_dir = Path("data")
    out_dir.mkdir(exist_ok=True)
    path = out_dir / f"aqi_{datetime.now():%Y%m%d_%H%M}.json"
    path.write_text(json.dumps(readings, indent=2))
    print("\nSaved to", path)