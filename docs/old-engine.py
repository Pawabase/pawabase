"""Asks the engine Pawabase had before (gatekit, in Python) what ours was asked. Usage: old-engine.py <gatekit/policy/engine.py> <cases>"""
import collections, importlib.util, json, sys

spec = importlib.util.spec_from_file_location("engine", sys.argv[1])
engine = importlib.util.module_from_spec(spec); sys.modules["engine"] = engine; spec.loader.exec_module(engine)

def named(c):
    if c == "public": return True
    if c == "service": return False
    if c == "authenticated": return {"authenticated": True}
    if c == "owner": return {"owner": True}
    if c == "mine": return {"any": [{"owner": True}, {"eq": ["$record.status", "public"]}]}
    if isinstance(c, dict):
        k, v = next(iter(c.items()))
        if k in ("all", "any"): return {k: [named(x) for x in v]}
        if k == "not": return {k: named(v)}
    return c

same = differ = refused = opened = 0
kinds = collections.Counter(); shown = collections.defaultdict(list)
for line in open(sys.argv[2]):
    case = json.loads(line)
    try: old = bool(engine.evaluate(named(case["condition"]), case["context"]))
    except Exception as error: refused += 1; kinds[f"old engine: {type(error).__name__} {error}"[:90]] += 1; continue
    if old == case["allowed"]: same += 1; continue
    differ += 1; opened += case["allowed"]
    if isinstance(case["condition"], dict) and next(iter(case["condition"])) not in ("all", "any", "not"):
        key = (next(iter(case["condition"])), case["allowed"])
        shown[key].append(case)
print(f"{same} the same, {differ} differ ({opened} allowed now and not before), {refused} the old one could not decide", *kinds.most_common(5), sep="\n")
def look(o, c): return engine.resolve(o, c["context"])
for key, cases in sorted(shown.items(), key=str):
    print(key, len(cases))
    for c in cases[:4]: a = next(iter(c["condition"].values())); print("   ", json.dumps(a), "=>", [look(x, c) for x in (a if isinstance(a, list) and len(a) == 2 else [a])])
