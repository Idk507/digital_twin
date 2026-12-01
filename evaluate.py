import json
import random
import re
import sys
from pathlib import Path

import llm
import reasoning_agent
import tools

RESULTS_FILE = Path("data") / "eval_results.json"
POLLUTANTS = ["PM2.5", "PM10", "Ozone", "Nitrogen dioxide", "Sulphur dioxide", "Carbon monoxide"]

PLAIN_SYSTEM = ("You answer questions about the current air quality in Indian cities. "
                "Answer briefly. Give your best estimate even if you are unsure.")
FLAT_SYSTEM = ("You answer questions about air quality using ONLY the data snapshot provided. "
               "If the answer is not in the snapshot, say you do not have it. Answer briefly.")
SYSTEMS = ["no_grounding", "flat_context", "ontology_agent"]


# ------------------------------------------------------------ ground-truth questions
def build_questions(n, seed=0):
    """Questions whose correct answers come straight from the live graph."""
    ranked = tools.rank_cities("worst", 20)["cities"]
    if len(ranked) < 3:
        raise SystemExit("Need at least 3 cities with data. Run orchestrator.py or stream.py first.")
    qs = []
    for r in ranked:
        c = r["city"]
        qs.append({"kind": "aqi", "q": f"What is the latest AQI in {c}?",
                   "expected": [str(r["aqi"])]})
        qs.append({"kind": "category", "q": f"Which health category is the air in {c} in right now?",
                   "expected": [r["category"]]})
        if r["dominant_pollutant"]:
            qs.append({"kind": "dominant",
                       "q": f"Which pollutant is the main driver of the AQI in {c}?",
                       "expected": [r["dominant_pollutant"]]})
        history = tools.get_city_history(c, 6)
        change = abs(history.get("aqi_change_over_period", 0))
        if len(history.get("readings", [])) >= 2 and change != 0:
            qs.append({"kind": "change",
                       "q": f"Look at the last 6 recorded readings for {c} (or fewer if fewer exist). "
                            "By how many AQI points did it change between the first and the last?",
                       "expected": [str(change)]})
    worst = [r["city"] for r in ranked if r["aqi"] == ranked[0]["aqi"]]
    best = [r["city"] for r in ranked if r["aqi"] == ranked[-1]["aqi"]]
    qs.append({"kind": "extreme", "q": "Which monitored city has the worst air right now?",
               "expected": worst})
    qs.append({"kind": "extreme", "q": "Which monitored city has the best air right now?",
               "expected": best})
    random.Random(seed).shuffle(qs)
    return qs[:n]


# ------------------------------------------------------------------------ scoring
def _has_number(text, number):
    return re.search(rf"(?<![\d.]){re.escape(number)}(?!\d|\.\d)", text) is not None


def _first_mentioned(text, names):
    """Which of these names does the answer mention first?"""
    best, best_pos = None, None
    for name in names:
        m = re.search(rf"(?<![\w.]){re.escape(name.lower())}(?!\w)", text)
        if m and (best_pos is None or m.start() < best_pos):
            best, best_pos = name, m.start()
    return best


def matches(kind, answer, expected, all_cities=()):
    text = (answer or "").lower()
    if kind in ("aqi", "change"):
        return any(_has_number(text, e) for e in expected)
    if kind == "category":
        label = expected[0].lower()
        pattern = r"(?<!very )\bunhealthy\b(?! for sensitive)" if label == "unhealthy" \
            else re.escape(label)
        return re.search(pattern, text) is not None
    if kind == "dominant":
        return _first_mentioned(text, POLLUTANTS) == expected[0]
    if kind == "extreme":
        return _first_mentioned(text, list(all_cities)) in expected
    return False


def _numbers(text):
    return re.findall(r"\d+\.\d+|\d{2,}", text or "")


def allowed_numbers():
    """Every number that really exists in the graph (statuses and histories)."""
    blob = [tools.rank_cities("worst", 20)]
    for name in tools.list_cities()["cities"]:
        blob.append(tools.get_city_status(name))
        blob.append(tools.get_city_history(name, 24))
    return set(re.findall(r"\d+\.\d+|\d+", json.dumps(blob)))


# ------------------------------------------------------------------------ running
def run_system(system, question, snapshot):
    if system == "no_grounding":
        return llm.run_agent(PLAIN_SYSTEM, question, tool_specs=[], max_tokens=800)
    if system == "flat_context":
        prompt = f"Data snapshot:\n{snapshot}\n\nQuestion: {question}"
        return llm.run_agent(FLAT_SYSTEM, prompt, tool_specs=[], max_tokens=800)
    return reasoning_agent.ask(question)


def main(n=15):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    questions = build_questions(n)
    cities = tools.list_cities()["cities"]
    snapshot = json.dumps(tools.rank_cities("worst", 20)["cities"])
    allowed = allowed_numbers()
    print(f"Evaluating {len(questions)} questions x {len(SYSTEMS)} systems "
          f"({len(questions) * len(SYSTEMS)} model runs)...\n")

    stats = {s: {"correct": 0, "n": 0, "seconds": 0.0, "tokens": 0, "tool_calls": 0,
                 "numbers": 0, "ungrounded": 0, "errors": 0, "by_kind": {}} for s in SYSTEMS}
    details = []

    for i, item in enumerate(questions, 1):
        row = {"question": item["q"], "kind": item["kind"], "expected": item["expected"], "answers": {}}
        for system in SYSTEMS:
            st = stats[system]
            st["n"] += 1
            try:
                r = run_system(system, item["q"], snapshot)
                answer = r["answer"]
                st["seconds"] += r["seconds"]
                st["tokens"] += r["usage"]["prompt_tokens"] + r["usage"]["completion_tokens"]
                st["tool_calls"] += len(r["tool_calls"])
            except Exception as e:
                answer, st["errors"] = f"(error: {e})", st["errors"] + 1
            ok = matches(item["kind"], answer, item["expected"], cities)
            nums = _numbers(answer)
            st["numbers"] += len(nums)
            st["ungrounded"] += sum(1 for x in nums if x not in allowed)
            st["correct"] += ok
            kind = st["by_kind"].setdefault(item["kind"], [0, 0])
            kind[0] += ok
            kind[1] += 1
            row["answers"][system] = {"correct": ok, "text": (answer or "")[:300]}
        details.append(row)
        print(f"  {i}/{len(questions)} " + "  ".join(
            f"{s}:{'ok' if row['answers'][s]['correct'] else 'X'}" for s in SYSTEMS))

    kinds = sorted({q["kind"] for q in questions})
    print("\n| System | Accuracy | Wrong-number rate | Avg time (s) | Avg tokens | Avg tool calls |")
    print("|---|---|---|---|---|---|")
    summary = {}
    for s in SYSTEMS:
        st, n_q = stats[s], stats[s]["n"]
        acc = 100 * st["correct"] / n_q
        wrong = 100 * st["ungrounded"] / st["numbers"] if st["numbers"] else 0.0
        summary[s] = {"accuracy_pct": round(acc, 1), "wrong_number_rate_pct": round(wrong, 1),
                      "avg_seconds": round(st["seconds"] / n_q, 2),
                      "avg_tokens": round(st["tokens"] / n_q),
                      "avg_tool_calls": round(st["tool_calls"] / n_q, 2),
                      "errors": st["errors"], "by_kind": st["by_kind"]}
        print(f"| {s} | {acc:.0f}% ({st['correct']}/{n_q}) | {wrong:.0f}% | "
              f"{summary[s]['avg_seconds']} | {summary[s]['avg_tokens']} | "
              f"{summary[s]['avg_tool_calls']} |")

    print("\nAccuracy by question type (correct/asked):")
    print("| Type | " + " | ".join(SYSTEMS) + " |")
    print("|---|" + "---|" * len(SYSTEMS))
    for k in kinds:
        cells = [f"{stats[s]['by_kind'].get(k, [0, 0])[0]}/{stats[s]['by_kind'].get(k, [0, 0])[1]}"
                 for s in SYSTEMS]
        print(f"| {k} | " + " | ".join(cells) + " |")

    RESULTS_FILE.parent.mkdir(exist_ok=True)
    RESULTS_FILE.write_text(json.dumps({"summary": summary, "details": details}, indent=2),
                            encoding="utf-8")
    print("\nFull results saved to", RESULTS_FILE)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 15)
