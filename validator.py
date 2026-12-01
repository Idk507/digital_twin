import json

from rdflib import Literal, RDF, RDFS, URIRef, XSD
from rdflib.namespace import OWL

import graph_store as gs

AQ = gs.AQ
MAX_TEXT = 1000


# ------------------------------------------------------------------ small helpers
def _name(term):
    return str(term).split("#")[-1]


def _short(term):
    if isinstance(term, Literal):
        text = str(term)
        return repr(text if len(text) <= 40 else text[:37] + "...")
    return _name(term)


def _names(terms):
    return sorted(_name(t) for t in terms)


def _classes(g):
    return set(g.subjects(RDF.type, OWL.Class))


def _properties(g):
    return set(g.subjects(RDF.type, OWL.ObjectProperty)) | \
           set(g.subjects(RDF.type, OWL.DatatypeProperty))


# ------------------------------------------------- turning agent JSON into triples
def _node(text):
    text = str(text).strip()
    if text.startswith("aq:"):
        text = text[3:]
    if not text:
        raise ValueError("A subject or predicate was empty")
    return AQ[text]


def _predicate(text):
    text = str(text).strip()
    if text in ("a", "rdf:type"):
        return RDF.type
    if text == "rdfs:label":
        return RDFS.label
    return _node(text)


def _object(value):
    if isinstance(value, float):
        return Literal(str(value), datatype=XSD.decimal)
    if isinstance(value, str) and value.strip().startswith("aq:"):
        return _node(value)
    return Literal(value)


def parse_claims(claims):
    """claims = [{"subject": ..., "predicate": ..., "object": ...}, ...]
    Text starting with 'aq:' is a node/term; any other text is a plain value."""
    if not isinstance(claims, list) or not claims:
        raise ValueError("claims must be a non-empty list")
    triples = []
    for i, c in enumerate(claims, 1):
        try:
            triples.append((_node(c["subject"]), _predicate(c["predicate"]), _object(c["object"])))
        except (KeyError, TypeError):
            raise ValueError(f"Claim {i} must have 'subject', 'predicate' and 'object'")
    return triples


# ------------------------------------------------------------------- the checking
def _datatype_ok(literal, expected):
    actual = literal.datatype or XSD.string
    if actual == expected:
        return True
    return expected == XSD.decimal and actual in (XSD.integer, XSD.decimal)


def validate_triples(g, triples, allowed_types=None):
    """Return a list of plain-English problems. Empty list = everything is valid.

    allowed_types: if given, the writer may only create and describe nodes of
    these classes (e.g. {AQ.Advisory}), so it cannot touch cities, readings, etc."""
    errors = []
    classes, props = _classes(g), _properties(g)
    allowed = set(allowed_types) if allowed_types else None

    # What type is each node? (existing graph + nodes the claims themselves declare)
    types = {}
    for s, _, o in g.triples((None, RDF.type, None)):
        types.setdefault(s, set()).add(o)
    for s, p, o in triples:
        if p == RDF.type:
            types.setdefault(s, set()).add(o)

    for s, p, o in triples:
        label = f"[{_name(s)} {_name(p)} {_short(o)}]"

        if p == RDF.type:
            if not isinstance(o, URIRef) or o not in classes:
                errors.append(f"{label} '{_short(o)}' is not a class in the ontology. "
                              f"Known classes: {', '.join(_names(classes))}.")
            elif allowed is not None and o not in allowed:
                errors.append(f"{label} you may only create nodes of type: "
                              f"{', '.join(_names(allowed))}.")
            continue

        if allowed is not None and not (types.get(s, set()) & allowed):
            errors.append(f"{label} you may only add facts about "
                          f"{', '.join(_names(allowed))} nodes, and '{_name(s)}' is not one.")
            continue

        if isinstance(o, Literal) and isinstance(str(o), str) and \
                (o.datatype is None or o.datatype == XSD.string) and len(str(o)) > MAX_TEXT:
            errors.append(f"{label} text is longer than {MAX_TEXT} characters.")
            continue

        if p == RDFS.label:
            if not isinstance(o, Literal):
                errors.append(f"{label} a label must be plain text.")
            continue

        if p not in props:
            errors.append(f"{label} '{_name(p)}' is not a property in the ontology. "
                          f"Known properties: {', '.join(_names(props))}.")
            continue

        domain = g.value(p, RDFS.domain)
        if domain is not None and domain not in types.get(s, set()):
            actual = ", ".join(_names(types.get(s, set()))) or "not declared as anything"
            errors.append(f"{label} '{_name(p)}' needs a {_name(domain)} as its subject, "
                          f"but '{_name(s)}' is {actual}.")
            continue

        expected = g.value(p, RDFS.range)
        if (p, RDF.type, OWL.ObjectProperty) in g:
            if not isinstance(o, URIRef):
                errors.append(f"{label} '{_name(p)}' must point to another node "
                              f"(write it as 'aq:Name'), not a plain value.")
            elif o not in types:
                errors.append(f"{label} the node '{_name(o)}' does not exist in the graph.")
            elif expected is not None and expected not in types[o]:
                actual = ", ".join(_names(types[o]))
                errors.append(f"{label} '{_name(p)}' must point to a {_name(expected)}, "
                              f"but '{_name(o)}' is {actual}.")
        else:
            if not isinstance(o, Literal):
                errors.append(f"{label} '{_name(p)}' must be a plain value, not a node.")
            elif expected is not None and not _datatype_ok(o, expected):
                errors.append(f"{label} '{_name(p)}' must be of type {_name(expected)}, "
                              f"but got {_short(o)}.")
    return errors


def add_validated(g, claims, allowed_types=None):
    """All-or-nothing: add the claims to the graph only if every one is valid."""
    try:
        triples = parse_claims(claims)
    except ValueError as e:
        return {"ok": False, "added": 0, "errors": [str(e)]}
    errors = validate_triples(g, triples, allowed_types)
    if errors:
        return {"ok": False, "added": 0, "errors": errors}
    before = len(g)
    for t in triples:
        g.add(t)
    return {"ok": True, "added": len(g) - before, "errors": []}


# ---------------------------------------------------------------------- demo
if __name__ == "__main__":
    # A throwaway graph, so this demo never touches your real data
    demo = gs.new_graph()
    fake = {"city": "Demo City", "latitude": 1.0, "longitude": 2.0,
            "time": "2026-01-01T00:30", "us_aqi": 210}
    reading = gs.add_reading(demo, fake)
    alert = gs.add_alert(demo, fake, "CATEGORY_CHANGE", "Demo City: Unhealthy -> Very unhealthy (worsened)")
    alert_id, reading_id = _name(alert), _name(reading)
    ADV = {AQ.Advisory}

    def advisory(n, *extra):
        base = [
            {"subject": f"aq:Advisory_{n}", "predicate": "a", "object": "aq:Advisory"},
            {"subject": f"aq:Advisory_{n}", "predicate": "aq:advisoryText",
             "object": "Avoid outdoor exertion today."},
            {"subject": f"aq:Advisory_{n}", "predicate": "aq:addressesAlert",
             "object": f"aq:{alert_id}"},
        ]
        return base + list(extra)

    cases = [
        ("1. A correct advisory", advisory(1), ADV, True),
        ("2. Invented property 'recommendsMask'", advisory(2, {"subject": "aq:Advisory_2",
            "predicate": "aq:recommendsMask", "object": "N95"}), ADV, False),
        ("3. Wrong subject type (a City given advisoryText)", [{"subject": "aq:City_Demo_City",
            "predicate": "aq:advisoryText", "object": "hello"}], None, False),
        ("4. Wrong range (advisory addresses a City, not an Alert)", [
            {"subject": "aq:Advisory_4", "predicate": "a", "object": "aq:Advisory"},
            {"subject": "aq:Advisory_4", "predicate": "aq:addressesAlert",
             "object": "aq:City_Demo_City"}], ADV, False),
        ("5. Dangling reference (alert does not exist)", [
            {"subject": "aq:Advisory_5", "predicate": "a", "object": "aq:Advisory"},
            {"subject": "aq:Advisory_5", "predicate": "aq:addressesAlert",
             "object": "aq:Alert_Nope"}], ADV, False),
        ("6. Wrong datatype (aqiValue must be a whole number)", [{"subject": f"aq:{reading_id}",
            "predicate": "aq:aqiValue", "object": "very high"}], None, False),
        ("7. Invented class 'Hospital'", [{"subject": "aq:Hospital_1", "predicate": "a",
            "object": "aq:Hospital"}], None, False),
        ("8. Trying to rewrite fixed knowledge (PM2.5 unit)", [{"subject": "aq:PM2_5",
            "predicate": "aq:unit", "object": "kg"}], ADV, False),
        ("9. One good advisory + one bad claim (all-or-nothing)", advisory(9, {"subject":
            "aq:Advisory_9", "predicate": "aq:recommendsMask", "object": "N95"}), ADV, False),
    ]

    passed = 0
    for title, claims, allowed, expect_ok in cases:
        size_before = len(demo)
        result = add_validated(demo, claims, allowed)
        correct = result["ok"] == expect_ok
        passed += correct
        print(f"\n{title}")
        print(f"   result: {'ACCEPTED' if result['ok'] else 'REJECTED'}"
              f"  ({'as expected' if correct else 'UNEXPECTED'})")
        for e in result["errors"]:
            print("   -", e)
        if not result["ok"] and len(demo) != size_before:
            print("   !! graph changed even though claims were rejected")
    print(f"\n{passed}/{len(cases)} cases behaved as expected.")