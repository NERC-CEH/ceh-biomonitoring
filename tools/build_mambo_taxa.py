"""Build the names table for MAMBO v3: GBIF key -> rank, scientific name, parent (genus or family).

MAMBO gives its answers as GBIF backbone keys only. The images pipeline needs names (for the results, species
lists and reports) and each species' genus and family (to sum scores up the tree), without going online during
a run. Run this once per MAMBO release, then commit the table:

    python tools/build_mambo_taxa.py            (uses the MAMBO model files, downloading them if needed)

Writes src/ceh_biomonitoring/pipelines/images/data/mambo-v3-taxa.csv.gz. Names come from the GBIF Backbone
Taxonomy (GBIF Secretariat, CC BY 4.0, https://doi.org/10.15468/39omei). The tree (which genus and family each
species is in) is MAMBO's own, so it matches how the model was trained.
"""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

OUT = Path(__file__).resolve().parents[1] / "src/ceh_biomonitoring/pipelines/images/data/mambo-v3-taxa.csv.gz"
API = "https://api.gbif.org/v1/species/"


def classes() -> dict:
    """MAMBO's classes.json (labels and parents for species, genus, family)."""
    from mambo_deploy.hub import load_bundle
    bundle = load_bundle("asgersvenning/MAMBO-v3", backend="onnx", embeddings=False)
    return bundle.classes if hasattr(bundle, "classes") else json.loads((Path(bundle) / "classes.json").read_text())


def gbif(session: requests.Session, key: str) -> dict:
    for attempt in range(5):
        try:
            r = session.get(API + key, timeout=60)
            if r.status_code == 404:
                return {}
            r.raise_for_status()
            return r.json()
        except requests.RequestException:
            time.sleep(2 * (attempt + 1))
    return {}


def main() -> None:
    try:
        import truststore
        truststore.inject_into_ssl()
    except ImportError:
        pass
    c = classes()
    ranks = ("species", "genus", "family")
    rows = []
    for r, labels in enumerate(c["labels"]):
        parent = c["parents"][r] if r < len(c["parents"]) else None
        up = c["labels"][r + 1] if r + 1 < len(c["labels"]) else None
        for i, key in enumerate(labels):
            rows.append({"key": str(key), "rank": ranks[r], "parent_key": str(up[parent[i]]) if parent else ""})
    print(f"{len(rows)} keys ({', '.join(f'{len(x)} {n}' for x, n in zip(c['labels'], ranks))}); asking GBIF ...")
    session = requests.Session()
    session.headers["User-Agent"] = "ceh-biomonitoring (MAMBO names table)"
    with ThreadPoolExecutor(12) as pool:
        info = list(pool.map(lambda row: gbif(session, row["key"]), rows))
    for row, j in zip(rows, info):
        row["name"] = j.get("canonicalName") or j.get("scientificName", "")
        row["gbif_status"] = j.get("taxonomicStatus", "")
        row["accepted_key"] = str(j.get("acceptedKey") or "") if j.get("taxonomicStatus", "ACCEPTED") != "ACCEPTED" else ""
    # names GBIF now treats as synonyms: the accepted name, so results use today's name
    todo = sorted({r["accepted_key"] for r in rows if r["accepted_key"]})
    with ThreadPoolExecutor(12) as pool:
        acc = dict(zip(todo, pool.map(lambda k: gbif(session, k), todo)))
    for row in rows:
        j = acc.get(row["accepted_key"], {})
        row["accepted_name"] = (j.get("canonicalName") or "") if row["accepted_key"] else ""
    t = pd.DataFrame(rows, columns=["key", "rank", "name", "parent_key", "gbif_status", "accepted_key",
                                    "accepted_name"])
    missing = t["name"].eq("").sum()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    t.to_csv(OUT, index=False, compression="gzip")
    print(f"Wrote {OUT} ({len(t)} rows; {missing} keys GBIF didn't know; "
          f"{t['gbif_status'].ne('ACCEPTED').sum()} not accepted names)")
    if missing:
        sys.exit("Some keys have no name: run it again (GBIF may have been busy).")


if __name__ == "__main__":
    main()
