# Air Quality Digital Twin: ontology-grounded multi-agent system

A near-real-time digital twin of air quality in Indian cities. Live data is turned into an
**OWL/RDF knowledge graph**, and a team of **agents** (statistical + LLM) reacts to changes.
Every agent reads facts through a fixed tool layer, and everything an LLM writes back to the
graph passes an **ontology validator** first.

> Data is modelled air quality (CAMS via Open-Meteo), not ground-station sensor readings.

## Architecture

```mermaid
flowchart LR
  A[Open-Meteo air quality API] --> B[Poller + event detection]
  B --> C[(RDF knowledge graph<br/>+ OWL ontology)]
  B --> D{LangGraph orchestrator}
  D --> E[Anomaly agent<br/>statistics]
  D --> F[Reasoning agent<br/>LLM + tools]
  D --> G[Advisory agent<br/>LLM + repair loop]
  E --> H[Tool layer<br/>read-only SPARQL]
  F --> H
  G --> H
  H --> C
  G --> I[Ontology validator]
  I --> C
  C --> J[Streamlit dashboard]
```

## What makes it different

- **Ontology as the contract.** `ontology.ttl` defines City, Reading, Measurement, Pollutant,
  AQICategory, Alert and Advisory plus the relationships between them. The AQI health bands
  live in the ontology, not in code.
- **Validated LLM writes.** The advisory agent proposes graph claims as JSON. A validator checks
  class and property names, domain/range, datatypes and dangling references, and a grounding
  check rejects numbers that are not in the facts. Rejection reasons are fed back to the model
  for a repair loop; after 3 failed attempts a template from the ontology is used instead.
- **Read-only tools.** Agents cannot touch the graph except through five typed query tools.
- **Event-driven.** A poller detects new data and health-band changes; only changes wake the agents.

## Agents

| Agent | Type | Job |
|---|---|---|
| Anomaly | rules + statistics | flags rapid jumps, skipped health bands, statistical outliers |
| Reasoning | LLM + tools | explains why a city's air is bad; answers questions |
| Advisory | LLM + validator | writes a public advisory and stores it as an Advisory node |

## Run it (Windows)

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env        # then add your Nebius key

python orchestrator.py 300    # terminal 1: poll every 5 minutes, run the agents
streamlit run app.py          # terminal 2: dashboard
python cities.py add Pune     # add a city while it runs
python evaluate.py 15         # measure accuracy against ground truth
```

## Results

Run `python evaluate.py` and paste your own numbers here. Questions are generated from the live
graph, so ground truth is known.

| System | Accuracy | Wrong-number rate | Avg time (s) | Avg tokens | Avg tool calls |
|---|---|---|---|---|---|
| LLM only (no grounding) | | | | | |
| LLM + flat data snapshot | | | | | |
| LLM + ontology tools (this project) | | | | | |

## Limitations

- Modelled data, refreshed roughly hourly; "real time" here means polling plus event detection.
- The validator checks that claims are well-formed against the ontology, not that they are true.
  Truth comes from reading facts through tools; the number-grounding check is a heuristic.
- The graph is an in-memory RDF graph saved to a file. A production version would use a triple store.
- Single process; no authentication on the dashboard.

## Files

`ontology.ttl` vocabulary | `fetch_aqi.py` data source | `cities.py` watchlist |
`graph_store.py` graph loader | `stream.py` poller and events | `tools.py` read-only tools |
`validator.py` ontology guardrail | `llm.py` model + tool loop | `*_agent.py` agents |
`orchestrator.py` LangGraph workflow | `app.py` dashboard | `evaluate.py` benchmark
