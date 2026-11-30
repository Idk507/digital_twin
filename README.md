# Phase 1: Foundations

Goal: prove the two building blocks work.
1. Nebius LLM: chat plus tool calling
2. Live data: real-time AQI from data.gov.in (CPCB stations)

## Setup
    python -m venv venv
    source venv/bin/activate        # Windows: venv\Scripts\activate
    pip install -r requirements.txt
    cp .env.example .env            # then add your keys

## Run
    python test_nebius.py
    python fetch_aqi.py Delhi

Phase 1 is done when both scripts run and you have a JSON file in data/.
