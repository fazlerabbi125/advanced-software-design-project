# Part 2: decomposition and MicroValid evidence

Everything needed to reproduce the decomposition (Baresi et al., 2017) and the static quality scores
(MicroValid, Cojocaru, Uta and Oprescu, 2019) used in the Part 2 report.

| File | What it is |
|---|---|
| `openapi.json` | OpenAPI spec generated from the monolith on main (ee40c49): 39 operations, the decomposition input |
| `baresi.py` | Python version of the paper's Algorithms 1 and 2 (term separation, Hungarian matching, grouping at `level`). spaCy vectors stand in for DISCO |
| `gym_vocab.json` | Our domain vocabulary (40 concepts), the paper's mitigation (a) for coarse results |
| `sens.py` | Runs the sensitivity grid (vocabulary, level, threshold) and scores each run against the Part 1 modules |
| `microvalid.py` | Python port of MicroValid's static checks, line by line from its Java source |
| `system_models.py` | Builds MicroValid input models (Service Cutter format) for each decomposition |
| `constraints.ocl` | Business rules as OCL, grouped by the service that owns the data (report section 3) |
| `models/` | The six system models scored in the report |
| `results/sensitivity.md` | Baresi precision and recall for every setting |
| `results/microvalid_results.md` | MicroValid scores for every decomposition |
| `results/validation.md` | Our port against the scores printed in the MicroValid paper |
| `../diagrams/12-msa-architecture.*` | Draft MSA architecture diagram (PlantUML) |

## Reproduce

The Schema.org tree and stop list come from the authors' repository and are not copied here:

```bash
cd docs/msa
gh api repos/mgarriga/decomposer/contents/schemaOrgTree.jsonld -H "Accept: application/vnd.github.raw" > schemaOrgTree.jsonld
gh api repos/mgarriga/decomposer/contents/stoplist.txt -H "Accept: application/vnd.github.raw" > stoplist.txt
```

Decomposition and sensitivity grid:

```bash
uv run --no-project --with spacy --with scipy --with numpy \
  --with "en_core_web_md @ https://github.com/explosion/spacy-models/releases/download/en_core_web_md-3.8.0/en_core_web_md-3.8.0-py3-none-any.whl" \
  python sens.py
```

MicroValid scores (run from `models/`):

```bash
cd models
python ../system_models.py
uv run --no-project --with nltk python ../microvalid.py --semantic model_*.json
```

## Notes for the report

- The port matches every score for MicroValid's "ideal" sample, and the paper's dependency and relations scores
  for all samples. The paper's printed size scores do not follow from its own published code, even using the counts
  the paper itself lists (see `results/validation.md`).
- Faithful quirks kept on purpose: the entity-duplicate check in the Java code never fires; the semantic mark is
  `|median similarity - 1| x 10`; any entity sent on more than one relation fails the relations test, so a broadcast
  event always scores 0 there.
- `final_six` maps the monolith's direct table access onto the six services; `final_six_designed` is the design,
  where cross-service writes become events and booking and access keep local copies.
