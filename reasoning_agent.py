import sys

import llm

SYSTEM = """You are the Reasoning Agent in a real-time air quality digital twin for Indian cities.
Your knowledge comes ONLY from tools that query a knowledge graph built on an ontology
(City -> Reading -> Measurement -> Pollutant, Reading -> AQI Category, Alert -> City).

Rules:
1. Get facts with tools. Never invent or estimate numbers; every number you state must come
   from a tool result.
2. To explain WHY air is bad, follow the graph: check the city's status (dominant pollutant,
   pollutant concentrations), its history (trend) and its recent alerts.
3. If data is missing or a tool returns an error, say so plainly. Do not fill gaps with guesses.
4. The air quality values are modelled data (CAMS, via Open-Meteo), not ground-station sensor
   readings. Say so if asked how accurate or official the data is.
5. Be concise: at most 5 sentences unless the user asks for more."""


def ask(question, verbose=False, max_steps=8):
    """Answer any question about the monitored cities."""
    return llm.run_agent(SYSTEM, question, max_steps=max_steps, verbose=verbose)


def explain_city(city, verbose=False):
    """A focused 'why is the air like this?' analysis."""
    return ask(
        f"Explain why the air quality in {city} is what it is right now. Cover: the current "
        "AQI and category, the dominant pollutant, the recent trend, and any recent alerts.",
        verbose=verbose,
    )


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    def show(result):
        print("\n" + result["answer"])
        print(f"\n[{result['steps']} steps, {len(result['tool_calls'])} tool calls, "
              f"{result['seconds']}s]\n")

    if len(sys.argv) > 1:
        show(ask(" ".join(sys.argv[1:]), verbose=True))
    else:
        print("Ask about air quality in the monitored cities. Press Enter on an empty line to quit.\n")
        while True:
            question = input("You: ").strip()
            if not question:
                break
            show(ask(question, verbose=True))
