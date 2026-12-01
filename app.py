import json
import time
from pathlib import Path

import pandas as pd
import streamlit as st
from rdflib import URIRef

import graph_store as gs
import reasoning_agent
import tools
from cities import load_watchlist

INSIGHTS_FILE = Path("data") / "insights.jsonl"

st.set_page_config(page_title="Air Quality Digital Twin", layout="wide")
st.title("Air Quality Digital Twin")
st.caption("Ontology-grounded multi-agent system for Indian cities. Values are modelled "
           "air quality (CAMS via Open-Meteo), not ground-station sensor readings.")

with st.sidebar:
    st.header("Controls")
    auto = st.checkbox("Auto-refresh every 30 seconds", value=False)
    if st.button("Refresh now"):
        st.rerun()
    st.caption("Keep `python orchestrator.py` running in another terminal so the data stays live.")


def local(term):
    return str(term).split("#")[-1]


def load_insights(limit=20):
    if not INSIGHTS_FILE.exists():
        return []
    lines = INSIGHTS_FILE.read_text(encoding="utf-8").splitlines()
    return [json.loads(x) for x in lines[-limit:]][::-1]


ranked = tools.rank_cities("worst", 20)["cities"]
city_names = [r["city"] for r in ranked]

tab_live, tab_city, tab_alerts, tab_insights, tab_chat, tab_graph = st.tabs(
    ["Live status", "City detail", "Alerts & advisories", "Agent insights",
     "Ask the analyst", "Graph explorer"])

# ----------------------------------------------------------------- live status
with tab_live:
    if not ranked:
        st.info("No data yet. Start `python orchestrator.py` (or `python stream.py`) first.")
    else:
        df = pd.DataFrame([{
            "City": r["city"], "AQI": r["aqi"], "Category": r["category"],
            "Dominant pollutant": r["dominant_pollutant"] or "n/a", "Observed at": r["time"],
        } for r in ranked])
        left, right = st.columns([3, 2])
        with left:
            st.dataframe(df, hide_index=True)
            st.bar_chart(df.set_index("City")["AQI"])
        with right:
            coords = {c["city"]: (c["latitude"], c["longitude"]) for c in load_watchlist()}
            points = [{"latitude": coords[r["city"]][0], "longitude": coords[r["city"]][1],
                       "size": r["aqi"] * 2000} for r in ranked if r["city"] in coords]
            if points:
                st.map(pd.DataFrame(points), latitude="latitude", longitude="longitude", size="size")

# ----------------------------------------------------------------- city detail
with tab_city:
    if not city_names:
        st.info("No data yet.")
    else:
        city = st.selectbox("City", city_names, key="detail_city")
        status = tools.get_city_status(city)
        a, b, c = st.columns(3)
        a.metric("AQI", status["aqi"])
        b.metric("Category", status["category"])
        c.metric("Dominant pollutant", status["dominant_pollutant"] or "n/a")
        st.info(status["health_guidance"])
        st.subheader("Pollutant concentrations")
        st.dataframe(pd.DataFrame([{"Pollutant": k, "Value": v["value"], "Unit": v["unit"]}
                                   for k, v in status["measurements"].items()]),
                     hide_index=True)
        history = tools.get_city_history(city, 24)
        if len(history["readings"]) >= 2:
            st.subheader("AQI over time")
            hist_df = pd.DataFrame({"Time": [r["time"] for r in history["readings"]],
                                    "AQI": [r["aqi"] for r in history["readings"]]})
            st.line_chart(hist_df.set_index("Time"))
        else:
            st.caption("History appears after the stream has collected a few readings.")

# ------------------------------------------------------------ alerts & advisories
with tab_alerts:
    query = """
    SELECT ?name ?time ?msg ?text WHERE {
        ?a a aq:Alert ;
           aq:concernsCity ?c ;
           aq:message ?msg ;
           aq:basedOnReading ?r .
        ?c aq:cityName ?name .
        ?r aq:observedAt ?time .
        OPTIONAL { ?adv aq:addressesAlert ?a ; aq:advisoryText ?text . }
    }
    ORDER BY DESC(?time)
    """
    rows = [{"Time": str(t), "City": str(n), "Alert": str(m),
             "Advisory": str(x) if x is not None else ""}
            for n, t, m, x in tools.get_graph().query(query, initNs=tools.NS)]
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True)
    else:
        st.info("No alerts yet. An alert is raised when a city moves to a different health category.")

# --------------------------------------------------------------- agent insights
with tab_insights:
    insights = load_insights()
    if not insights:
        st.info("No agent activity yet. Agents run when a city's health category changes "
                "or an anomaly is detected.")
    for row in insights:
        with st.expander(f"{row['ts']}  |  {row['city']}  |  {row['event']}"):
            st.write("Agents run:", " -> ".join(row["agents_run"]))
            if row.get("anomaly"):
                for f in row["anomaly"]["findings"]:
                    st.warning(f"{f['kind']}: {f['detail']}")
            if row.get("explanation"):
                st.markdown("**Reasoning agent**")
                st.write(row["explanation"])
            adv = row.get("advisory")
            if adv:
                st.markdown(f"**Advisory agent** (source: {adv.get('source')}, "
                            f"attempts: {adv.get('attempts')})")
                st.success(adv.get("text", ""))

# ---------------------------------------------------------------------- chat
with tab_chat:
    if "chat" not in st.session_state:
        st.session_state.chat = []
    for m in st.session_state.chat:
        with st.chat_message(m["role"]):
            st.write(m["content"])
            if m.get("tools"):
                with st.expander("Tools the agent used"):
                    st.code("\n".join(m["tools"]))
    question = st.chat_input("Ask about air quality, e.g. 'Why is Lucknow so bad right now?'")
    if question:
        st.session_state.chat.append({"role": "user", "content": question})
        with st.chat_message("user"):
            st.write(question)
        with st.chat_message("assistant"):
            with st.spinner("The agent is querying the knowledge graph..."):
                try:
                    result = reasoning_agent.ask(question)
                    answer = result["answer"] or "(no answer)"
                    used = [f"{t['tool']}({t['arguments']})" for t in result["tool_calls"]]
                except Exception as e:
                    answer, used = f"Sorry, the agent failed: {e}", []
            st.write(answer)
            if used:
                with st.expander("Tools the agent used"):
                    st.code("\n".join(used))
        st.session_state.chat.append({"role": "assistant", "content": answer, "tools": used})

# ------------------------------------------------------------- graph explorer
with tab_graph:
    st.write("Every fact below is a triple in the knowledge graph: "
             "subject - predicate - object, using only terms defined in `ontology.ttl`.")
    if not city_names:
        st.info("No data yet.")
    else:
        pick = st.selectbox("City", city_names, key="graph_city")
        g = tools.get_graph()
        latest = tools._latest_by_city(tools._readings(g))[pick.lower()]
        reading = latest["uri"]
        city_node = gs.AQ["City_" + gs.slug(latest["city"])]
        triples = []

        def add(subject):
            for p, o in g.predicate_objects(subject):
                if p == gs.AQ.hasReading and o != reading:
                    continue            # show only the newest reading
                triples.append({"subject": local(subject), "predicate": local(p),
                                "object": local(o) if isinstance(o, URIRef) else str(o)})

        add(city_node)
        add(reading)
        for m in g.objects(reading, gs.AQ.hasMeasurement):
            add(m)
        st.dataframe(pd.DataFrame(triples), hide_index=True)

if auto:
    time.sleep(30)
    st.rerun()
