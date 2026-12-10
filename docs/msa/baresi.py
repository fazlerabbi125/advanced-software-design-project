"""Prototype of Baresi et al. (2017) interface-analysis decomposition for an OpenAPI spec.

Steps (Algorithms 1 and 2 of the paper):
  1. Term separation of each operation and its resources (path, params, request/response schemas).
  2. Map each identifier onto Schema.org concepts with a word-similarity fitness function
     and the Hungarian algorithm (score = sum of assigned pair similarities / N).
  3. The best concept per operation is its reference concept.
  4. Group operations whose reference concepts share an ancestor at depth `level`.

Deviation from the paper: DISCO is replaced by spaCy word vectors (distributional, like DISCO).
"""
import json, re, sys, collections
import numpy as np
from scipy.optimize import linear_sum_assignment
import spacy

spec_path, tree_path, stop_path = sys.argv[1:4]
LEVEL = int(sys.argv[4]) if len(sys.argv) > 4 else 2
THRESH = float(sys.argv[5]) if len(sys.argv) > 5 else 0.0

nlp = spacy.load("en_core_web_md")
STOP = {l.strip().lower() for l in open(stop_path) if l.strip()}
# domain/context stop words allowed by the paper: API noise, CRUD and HTTP verbs, pronouns
STOP |= {"api", "v1", "me", "my", "id", "ids", "get", "post", "put", "patch", "delete", "list",
         "create", "update", "add", "new", "all", "the", "of", "to", "for", "and", "by", "in",
         "request", "response", "read", "page", "cursor", "detail", "validation", "error",
         "http", "body", "item", "items", "uuid", "str", "int", "current", "upcoming"}


def split_terms(s):
    s = re.sub(r"\{[^}]*\}", " ", s)
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s)
    words = re.split(r"[^A-Za-z]+", s)
    return [w.lower() for w in words if w and w.lower() not in STOP and len(w) > 1]


def vec(w, cache={}):
    if w not in cache:
        t = nlp.vocab[w]
        cache[w] = t.vector / (t.vector_norm or 1) if t.has_vector else None
    return cache[w]


def sim(a, b):
    if a == b:
        return 1.0
    va, vb = vec(a), vec(b)
    if va is None or vb is None:
        return 0.0
    return max(0.0, float(va @ vb))


# ---- reference vocabulary (Schema.org tree from the authors' repo) ----
tree = json.load(open(tree_path))
concepts, parent, depth = [], {}, {}
def walk(n, d=0, p=None):
    name = n["name"]; concepts.append(name); parent[name] = p; depth[name] = d
    for c in n.get("children", []):
        walk(c, d + 1, name)
walk(tree)
# Action subtypes describe verbs, not resources; we stripped the verbs, so leave Actions out
def under(c, root):
    while c:
        if c == root:
            return True
        c = parent[c]
    return False
concepts = [c for c in concepts if c != "Thing" and not under(c, "Action")]
cterms = {c: split_terms(c) or [c.lower()] for c in concepts}


def score(t_words, c_words):
    M = np.array([[sim(a, b) for b in c_words] for a in t_words])
    r, k = linear_sum_assignment(-M)
    return M[r, k].sum() / max(len(t_words), len(c_words))


def best_concept(words):
    best = max(concepts, key=lambda c: score(words, cterms[c]))
    return best, score(words, cterms[best])


def ancestor(c, level):
    while c and depth[c] > level:
        c = parent[c]
    return c


# ---- input: operations and their resources ----
spec = json.load(open(spec_path))
schemas = spec.get("components", {}).get("schemas", {})
def ref_names(o):
    out = []
    def visit(x):
        if isinstance(x, dict):
            if "$ref" in x:
                out.append(x["$ref"].split("/")[-1])
            for v in x.values():
                visit(v)
        elif isinstance(x, list):
            for v in x:
                visit(v)
    visit(o)
    return out

rows = []
for path, item in spec["paths"].items():
    for method, op in item.items():
        if path == "/health":
            continue
        fname = re.sub(r"_api_v1.*$", "", op["operationId"])
        identifiers = [fname] + [p for p in path.split("/") if p and "{" not in p]
        identifiers += [p["name"] for p in op.get("parameters", [])]
        identifiers += ref_names(op.get("requestBody", {})) + ref_names(op.get("responses", {}).get("200", op.get("responses", {})))
        votes = collections.Counter()
        detail = []
        for ident in identifiers:
            w = split_terms(ident)
            if not w:
                continue
            c, s = best_concept(w)
            if s >= THRESH:
                votes[c] += s
                detail.append((ident, c, round(s, 2)))
        ref = votes.most_common(1)[0][0] if votes else None
        rows.append({"op": f"{method.upper()} {path}", "name": fname, "tag": (op.get("tags") or ["?"])[0],
                     "concept": ref, "group": ancestor(ref, LEVEL) if ref else "N/A", "detail": detail})

groups = collections.defaultdict(list)
for r in rows:
    groups[r["group"]].append(r)
json.dump(rows, open(spec_path.replace(".json", f"_baresi_L{LEVEL}.json"), "w"), indent=1)
print(f"level={LEVEL} threshold={THRESH}: {len(rows)} operations -> {len(groups)} candidate services\n")
for g, rs in sorted(groups.items(), key=lambda x: -len(x[1])):
    print(f"## {g}  ({len(rs)} ops; current modules: {dict(collections.Counter(r['tag'] for r in rs))})")
    for r in rs:
        print(f"   {r['name']:40} -> {r['concept']}")
