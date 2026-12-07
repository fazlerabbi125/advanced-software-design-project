"""Python port of MicroValid's static checks (Cojocaru, Uta and Oprescu, 2019).

Ported line by line from github.com/michelcojocaru/MasterProject (src/main/java/com/thesis/validator):
MathOperations, Operations, GranularityChecker, CouplingChecker, CohesionChecker, GraphOperations, NLPOperations.

Input: a system model in Service Cutter's output format
  {"name", "services":[{"name","nanoentities":["Entity.field",...]}],
   "relations":[{"serviceA","serviceB","sharedEntities":[...],"direction":"INCOMING|OUTGOING|BIDIRECTIONAL"}],
   "useCaseResponsibility":{"<service name>":["use case", ...]}}
Optional: --loc service=lines,... for the lines-of-code test (after implementation).

Score of every distribution test = |Cv - 1| * 10, Cv = population std / mean (or median), as in the Java code.
Faithful quirks kept on purpose (and reported): the entity-duplicate check never fires (the Java passes a list,
not a Service, so it collects nothing); the semantic mark is |median similarity - 1| * 10.
"""
import json, re, sys, argparse, statistics


def norm(xs):
    m = max(xs) if xs else 0
    return [x / m for x in xs] if m > 0 else list(xs)


def cv(xs, avg="MEAN"):
    n = len(xs)
    if n == 0:
        return 0.0
    mean = sum(xs) / n
    sd = (sum((x - mean) ** 2 for x in xs) / n) ** 0.5
    centre = statistics.median(xs) if avg == "MEDIAN" else mean
    return sd / centre if centre else float("inf")


def mark(xs, avg):
    return round(abs(cv(xs, avg) - 1) * 10, 1)


def entities_of(names):
    return {n.split(".")[0] for n in names}


def balanced(scores):
    terminal = sum(1 for s in scores if s == 0)
    diffs = sum(1 for a, b in zip(scores, scores[1:]) if a != b)
    return terminal <= 1 and diffs <= 1


def tarjan(nodes, edges):
    index, low, stack, on, out, i = {}, {}, [], set(), [], [0]
    adj = {n: [] for n in nodes}
    for a, b in edges:
        adj[a].append(b)
    def strong(v):
        index[v] = low[v] = i[0]; i[0] += 1; stack.append(v); on.add(v)
        for w in adj[v]:
            if w not in index:
                strong(w); low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop(); on.discard(w); comp.append(w)
                if w == v:
                    break
            out.append(comp)
    for n in nodes:
        if n not in index:
            strong(n)
    return out


def semantic(services, wn_sim):
    def split(e):
        # same camelCase split as NLPOperations.splitWords (Python needs fixed-width look-behinds)
        return re.split(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", e) or [e]
    def med(xs):
        m = statistics.median(xs) if xs else 0.0
        return m if m != 0.0 else (sum(xs) / len(xs) if xs else 0.0)
    sims = []
    for s in services:
        ents = sorted(entities_of(s["nanoentities"]))
        if len(ents) > 1:
            for i in range(len(ents)):
                for j in range(i + 1, len(ents)):
                    a, b = [w for w in split(ents[i]) if w], [w for w in split(ents[j]) if w]
                    if len(a) > 1 or len(b) > 1:
                        sims.append(med([wn_sim(x, y) for x in a for y in b]))
                    else:
                        sims.append(wn_sim(ents[i], ents[j]))
        elif len(ents) == 1:
            sims.append(0.0)
    return round(abs(med(sims) - 1) * 10, 1)


def validate(model, avg="MEAN", loc=None, wn_sim=None):
    S = model["services"]; names = [s["name"] for s in S]
    rel = model.get("relations") or []
    ucr = model.get("useCaseResponsibility") or {}
    res = {}
    # Granularity
    res["granularity.nanoentities"] = mark(norm([len(set(s["nanoentities"])) for s in S]), avg)
    if loc:
        res["granularity.loc"] = mark(norm([loc[n] for n in names]), avg)
    # Coupling
    if rel:
        out = {n: 0 for n in names}
        for r in rel:
            d = r["direction"]
            if d == "INCOMING":
                out[r["serviceB"]] += 1
            elif d == "OUTGOING":
                out[r["serviceA"]] += 1
            else:
                out[r["serviceA"]] += 1; out[r["serviceB"]] += 1
        sc = [out[n] for n in names]
        res["coupling.dependencies"] = 10.0 if balanced(sc) else mark(sc, avg)
        # As in GraphOperations.java: OUTGOING is A->B, anything else (INCOMING and BIDIRECTIONAL) is B->A
        edges = [((r["serviceA"], r["serviceB"]) if r["direction"] == "OUTGOING" else (r["serviceB"], r["serviceA"])) for r in rel]
        comps = tarjan(names, edges)
        res["coupling.scc"] = round(len(comps) / len(names) * 10, 1)
        res["_cycles"] = [c for c in comps if len(c) > 1]
    # Cohesion
    res["cohesion.entities"] = mark(norm([len(entities_of(s["nanoentities"])) for s in S]), avg)
    if rel:
        seen = {}
        for r in rel:
            for e in entities_of(r["sharedEntities"]):
                seen[e] = seen.get(e, 0) + 1
        dup = [e for e, c in seen.items() if c > 1]
        res["cohesion.relations"] = 0.0 if dup else mark([len(entities_of(r["sharedEntities"])) for r in rel], avg)
        res["_published_language_duplicates"] = dup
    if ucr:
        allu = [u for v in ucr.values() for u in v]
        res["cohesion.responsibilities"] = 0.0 if len(allu) != len(set(allu)) else mark([len(v) for v in ucr.values()], avg)
    if wn_sim:
        res["cohesion.semantic"] = semantic(S, wn_sim)
    for chk in ("granularity", "coupling", "cohesion"):
        vals = [v for k, v in res.items() if k.startswith(chk + ".")]
        if vals:
            res[chk] = round(sum(vals) / len(vals), 1)
    return res


def wup():
    import nltk
    from nltk.corpus import wordnet as wn
    try:
        wn.synsets("dog")
    except LookupError:
        nltk.download("wordnet", quiet=True)
    def sim(a, b):
        sa, sb = wn.synsets(a.lower(), "n"), wn.synsets(b.lower(), "n")
        if not sa or not sb:
            return 0.0
        return sa[0].wup_similarity(sb[0]) or 0.0  # first sense, like WS4J's MFS setting
    return sim


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="+")
    ap.add_argument("--avg", default="MEAN", choices=["MEAN", "MEDIAN"])
    ap.add_argument("--semantic", action="store_true")
    ap.add_argument("--loc", help="service=lines,service=lines")
    a = ap.parse_args()
    loc = dict((k, int(v)) for k, v in (p.split("=") for p in a.loc.split(","))) if a.loc else None
    sim = wup() if a.semantic else None
    for f in a.models:
        r = validate(json.load(open(f, encoding="utf-8-sig")), a.avg, loc, sim)
        print(f, json.dumps(r))
