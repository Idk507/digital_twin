import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from rdflib import RDF

import advisory_agent
import anomaly_agent
import graph_store as gs
import reasoning_agent
import stream
from fetch_aqi import fetch_all_cities

POLL_SECONDS = int(sys.argv[1]) if len(sys.argv) > 1 else 300
INSIGHTS_FILE = Path("data") / "insights.jsonl"
MAX_LLM_EVENTS_PER_POLL = 4     # protects your API budget during big changes


class State(TypedDict, total=False):
    event: dict
    anomaly: dict
    explanation: str
    advisory: dict
    path: list


def build_pipeline(g):
    """Wire the agents together as a LangGraph workflow.

        event -> anomaly agent -> (category change?) -> reasoning agent
                                        -> (worsened to a risky band?) -> advisory agent
    """

    def anomaly_node(state):
        found = anomaly_agent.detect(state["event"]["reading"])
        return {"anomaly": found or {}, "path": state.get("path", []) + ["anomaly"]}

    def reasoning_node(state):
        result = reasoning_agent.explain_city(state["event"]["reading"]["city"])
        return {"explanation": result["answer"], "path": state["path"] + ["reasoning"]}

    def advisory_node(state):
        outcome = advisory_agent.write_advisory(g, state["event"]["reading"])
        return {"advisory": outcome, "path": state["path"] + ["advisory"]}

    def after_anomaly(state):
        return "reasoning" if state["event"]["type"] == "CATEGORY_CHANGE" else "stop"

    def after_reasoning(state):
        event = state["event"]
        worsened = "worsened" in event["message"]
        risky = stream.category_severity(g, event["reading"]["us_aqi"]) >= 3
        return "advisory" if (worsened and risky) else "stop"

    builder = StateGraph(State)
    builder.add_node("anomaly", anomaly_node)
    builder.add_node("reasoning", reasoning_node)
    builder.add_node("advisory", advisory_node)
    builder.add_edge(START, "anomaly")
    builder.add_conditional_edges("anomaly", after_anomaly, {"reasoning": "reasoning", "stop": END})
    builder.add_conditional_edges("reasoning", after_reasoning, {"advisory": "advisory", "stop": END})
    builder.add_edge("advisory", END)
    return builder.compile()


def record_insight(event, final):
    """Append what the agents concluded to data/insights.jsonl (the dashboard reads it)."""
    if not (final.get("anomaly") or final.get("explanation") or final.get("advisory")):
        return
    INSIGHTS_FILE.parent.mkdir(exist_ok=True)
    row = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "city": event["reading"]["city"],
        "event": event["message"],
        "agents_run": final.get("path", []),
        "anomaly": final.get("anomaly") or None,
        "explanation": final.get("explanation"),
        "advisory": final.get("advisory"),
    }
    with open(INSIGHTS_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def run_once(g, last, pipeline):
    """One poll: fetch -> update graph -> hand events to the agents."""
    events = stream.process(g, last, fetch_all_cities())
    size_after_stream = len(g)
    # A city that changed category is handled once, via its CATEGORY_CHANGE event
    changed = {e["reading"]["city"] for e in events if e["type"] == "CATEGORY_CHANGE"}
    interesting = [e for e in events
                   if e["type"] == "CATEGORY_CHANGE"
                   or (e["type"] == "NEW_DATA" and e["reading"]["city"] not in changed)]
    # Category changes first, since they are the ones that use the LLM agents
    interesting.sort(key=lambda e: e["type"] != "CATEGORY_CHANGE")

    llm_events = 0
    for event in interesting:
        if event["type"] == "CATEGORY_CHANGE":
            if llm_events >= MAX_LLM_EVENTS_PER_POLL:
                print(f"  (skipped agents for {event['message']}: per-poll limit reached)")
                continue
            llm_events += 1
        try:
            final = pipeline.invoke({"event": event, "path": []})
        except Exception as e:      # one failing agent must never stop the stream
            print(f"  [agent error] {event['message']}: {e}")
            continue
        record_insight(event, final)
        if final.get("anomaly"):
            kinds = ", ".join(f["kind"] for f in final["anomaly"]["findings"])
            print(f"  [anomaly]  {final['anomaly']['city']}: {kinds}")
        if final.get("explanation"):
            print(f"  [reasoning] {final['explanation'][:300]}")
        if final.get("advisory"):
            a = final["advisory"]
            print(f"  [advisory]  ({a.get('source')}, attempts={a.get('attempts')}) {a.get('text')}")
    if len(g) != size_after_stream:
        gs.save_graph(g)        # persist advisories added by the advisory agent
    return events


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    g = gs.new_graph()
    if gs.GRAPH_FILE.exists():
        g.parse(gs.GRAPH_FILE, format="turtle")
        print(f"Loaded existing graph: {len(g)} triples")
    pipeline = build_pipeline(g)
    last = {}
    print(f"Multi-agent twin running. Polling every {POLL_SECONDS}s. Press Ctrl+C to stop.\n")

    while True:
        events = run_once(g, last, pipeline)
        now = datetime.now().strftime("%H:%M:%S")
        alerts = len(list(g.subjects(RDF.type, gs.AQ.Alert)))
        advisories = len(list(g.subjects(RDF.type, gs.AQ.Advisory)))
        print(f"[{now}] {len(events)} events | graph: {len(g)} triples, "
              f"{alerts} alerts, {advisories} advisories")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
