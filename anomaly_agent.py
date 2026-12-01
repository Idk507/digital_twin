import statistics

import graph_store as gs
import tools

JUMP_THRESHOLD = 50     # AQI points in a single reading
Z_THRESHOLD = 3.0       # standard deviations from the recent average
MIN_HISTORY = 5         # readings needed before the statistical test is used


def _severity(aqi):
    g = tools.get_graph()
    cat = gs.category_for(g, aqi)
    return int(g.value(cat, gs.AQ.severity)) if cat else 0


def detect(reading):
    """Look at a city's recent history and flag unusual behaviour.

    This agent uses rules and statistics, not an LLM, so it is fast, free and predictable.
    It reads data only through the same tool layer as the other agents.
    Returns a dict describing what looks unusual, or None if all looks normal."""
    history = tools.get_city_history(reading["city"], limit=24)
    if "error" in history:
        return None
    values = [r["aqi"] for r in history["readings"]]
    if len(values) < 2:
        return None

    latest, previous = values[-1], values[-2]
    jump = latest - previous
    findings = []

    if jump >= JUMP_THRESHOLD:
        findings.append(("RAPID_RISE", f"AQI rose {jump} points in one reading ({previous} -> {latest})"))
    elif jump <= -JUMP_THRESHOLD:
        findings.append(("RAPID_DROP", f"AQI fell {-jump} points in one reading ({previous} -> {latest})"))

    band_jump = _severity(latest) - _severity(previous)
    if band_jump >= 2:
        findings.append(("BAND_SKIP", f"Air quality jumped {band_jump} health bands at once"))

    if len(values) > MIN_HISTORY:
        base = values[:-1]
        mean = statistics.mean(base)
        spread = max(statistics.pstdev(base), 5.0)   # floor avoids huge z-scores on flat data
        z = (latest - mean) / spread
        if abs(z) >= Z_THRESHOLD and abs(jump) >= 25:
            findings.append(("STATISTICAL_OUTLIER",
                             f"{z:+.1f} standard deviations from the recent average of {mean:.0f}"))

    if not findings:
        return None
    return {
        "city": reading["city"],
        "time": reading["time"],
        "aqi": latest,
        "findings": [{"kind": k, "detail": d} for k, d in findings],
        "score": len(findings),
    }
