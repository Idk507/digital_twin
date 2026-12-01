import json
import re

from rdflib import RDF

import graph_store as gs
import llm
import tools
import validator

AQ = gs.AQ
ALLOWED = {AQ.Advisory}     # this agent may only create and describe Advisory nodes
MAX_ATTEMPTS = 3
MAX_TEXT = 400

SYSTEM = """You write short public health advisories for an air quality alert.
Reply with ONLY a JSON list of claims and no other text. Each claim looks like
{"subject": "...", "predicate": "...", "object": "..."}.

Allowed vocabulary (anything else is rejected by a validator):
- class: aq:Advisory
- property aq:advisoryText   (plain text, at most 400 characters)
- property aq:addressesAlert (points to the alert node you are given)
Text starting with "aq:" is a node or term; any other text is a plain value.
The predicate "a" means "is a".

Write exactly 3 claims:
1. the advisory node "a" aq:Advisory
2. the advisory node aq:advisoryText "<your text>"
3. the advisory node aq:addressesAlert the alert node

Rules for the advisory text: plain language for residents, at most 2 sentences, based ONLY
on the facts provided. Every number you mention must appear in the facts. Do not give
medical diagnoses."""


def _numbers(text):
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def grounding_errors(text, allowed_source):
    """Cheap hallucination check: every number in the text must appear in the facts."""
    allowed = _numbers(allowed_source)
    return [f"The advisory text mentions the number {n}, which is not in the facts. "
            "Remove it or use a number from the facts."
            for n in sorted(_numbers(text) - allowed)]


def _parse_claims(text):
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        raise ValueError("Your reply must be a JSON list of claims.")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise ValueError(f"Your reply was not valid JSON: {e}")


def _check(g, claims, advisory_id, alert_id, facts_source):
    """All the checks a reply must pass. Returns (triples, errors)."""
    try:
        triples = validator.parse_claims(claims)
    except ValueError as e:
        return None, [str(e)]

    errors = validator.validate_triples(g, triples, ALLOWED)

    adv, alert = AQ[advisory_id], AQ[alert_id]
    for s, p, o in triples:
        if s != adv:
            errors.append(f"Every claim must be about aq:{advisory_id}, but one is about "
                          f"'{str(s).split('#')[-1]}'.")
            break
    if not any(p == AQ.addressesAlert and o == alert for _, p, o in triples):
        errors.append(f"One claim must link aq:{advisory_id} to aq:{alert_id} with aq:addressesAlert.")
    texts = [str(o) for _, p, o in triples if p == AQ.advisoryText]
    if len(texts) != 1:
        errors.append("There must be exactly one aq:advisoryText claim.")
    for text in texts:
        if len(text) > MAX_TEXT:
            errors.append(f"The advisory text is {len(text)} characters; the limit is {MAX_TEXT}.")
        errors += grounding_errors(text, facts_source)
    return triples, errors


def write_advisory(g, reading, max_attempts=MAX_ATTEMPTS):
    """Write an Advisory node for the category-change alert of this reading.

    The LLM proposes claims; the ontology validator and a grounding check gate every
    attempt; rejection reasons are fed back so the model can repair its answer.
    If it still fails, a template built from the ontology's own guidance is used."""
    alert_id = f"Alert_{gs.key_for(reading)}_CATEGORY_CHANGE"
    advisory_id = f"Advisory_{gs.key_for(reading)}"

    if (AQ[alert_id], RDF.type, AQ.Alert) not in g:
        return {"ok": False, "error": f"Alert {alert_id} is not in the graph."}
    if (AQ[advisory_id], RDF.type, AQ.Advisory) in g:
        return {"ok": True, "source": "existing", "attempts": 0, "advisory_id": advisory_id,
                "text": str(g.value(AQ[advisory_id], AQ.advisoryText)), "errors_seen": []}

    alert_message = str(g.value(AQ[alert_id], AQ.message))
    facts = tools.get_city_status(reading["city"])
    facts_source = json.dumps(facts, sort_keys=True) + " " + alert_message

    task = (f"Alert: {alert_message}\n"
            f"Alert node: aq:{alert_id}\n"
            f"Use this name for the advisory node: aq:{advisory_id}\n"
            f"Facts from the knowledge graph:\n{json.dumps(facts, indent=1)}")

    errors_seen, feedback = [], ""
    for attempt in range(1, max_attempts + 1):
        reply = llm.run_agent(SYSTEM, task + feedback, tool_specs=[], max_tokens=800)["answer"]
        try:
            claims = _parse_claims(reply)
            triples, errors = _check(g, claims, advisory_id, alert_id, facts_source)
        except ValueError as e:
            triples, errors = None, [str(e)]

        if not errors:
            for t in triples:
                g.add(t)
            text = next(str(o) for _, p, o in triples if p == AQ.advisoryText)
            return {"ok": True, "source": "llm", "attempts": attempt,
                    "advisory_id": advisory_id, "text": text, "errors_seen": errors_seen}

        errors_seen.extend(errors)
        feedback = ("\n\nYour previous reply was REJECTED for these reasons:\n- "
                    + "\n- ".join(errors)
                    + "\nFix every problem and reply again with ONLY the JSON list.\n"
                    + f"Previous reply:\n{reply}")

    # Fallback: build the advisory from the ontology's own guidance text
    text = f"{reading['city']}: air quality is {facts.get('category', 'unknown')}. " \
           f"{facts.get('health_guidance', '')}".strip()[:MAX_TEXT]
    claims = [
        {"subject": f"aq:{advisory_id}", "predicate": "a", "object": "aq:Advisory"},
        {"subject": f"aq:{advisory_id}", "predicate": "aq:advisoryText", "object": text},
        {"subject": f"aq:{advisory_id}", "predicate": "aq:addressesAlert", "object": f"aq:{alert_id}"},
    ]
    outcome = validator.add_validated(g, claims, ALLOWED)
    return {"ok": outcome["ok"], "source": "fallback", "attempts": max_attempts,
            "advisory_id": advisory_id, "text": text, "errors_seen": errors_seen}
