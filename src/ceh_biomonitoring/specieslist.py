"""cehbio species-list: the species GBIF has records of in a country, or near a site, as a starting point.

    cehbio species-list --taxon moths --country "Costa Rica" --out costa_rica_moths.csv
    cehbio species-list --taxon birds --lat 51.60 --lon -1.12 --radius-km 25 --since 2015 --out site_birds.csv

Only records marked present, with no location problems GBIF has flagged, and not fossils, are counted.
Every species gets its number of GBIF records there, and species with only a few are marked to check.

THIS IS A STARTING POINT, NOT A CHECKLIST. GBIF records include misidentified, old, vagrant and introduced
species, and miss species nobody has recorded or shared, which matters most in poorly recorded places.
Where a national or regional checklist exists, use it instead; and have someone who knows the local fauna
go through the list before you give it to a pipeline (--set species_list=<file>) or to experts.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

from .validation import gbif

GROUPS = {"birds": "Aves", "bats": "Chiroptera", "moths": "Lepidoptera"}
FEW = gbif.FEW_RECORDS
SHORT = 30                    # fewer species than this: say the list is probably far from complete


def area_counts(bb: "gbif.Backbone", area: dict, higher_key: int, since: int | None = None) -> dict[str, int] | None:
    """{speciesKey: records} for a higher taxon in an area: {'country': 'CR'} or {'geoDistance': 'lat,lon,25km'}."""
    tag = "_".join(f"{k}-{v}" for k, v in sorted(area.items())).replace(",", "_").replace(".", "p")
    f = bb.dir / "areas" / f"{tag}_{higher_key}_since{since or 0}.json"
    if f.exists():
        d = json.loads(f.read_text(encoding="utf-8"))
        if (date.today() - date.fromisoformat(d["fetched"][:10])).days <= gbif.MAX_AGE_DAYS or bb.offline:
            return d["counts"]
    filters = dict(occurrenceStatus="PRESENT", hasGeospatialIssue="false", basisOfRecord=gbif.RECORD_KINDS, **area)
    if since:
        filters["year"] = f"{int(since)},{date.today().year}"
    counts, offset, step = {}, 0, 1000
    while True:
        r = bb._get("occurrence/search", taxonKey=higher_key, limit=0, facet="speciesKey", facetLimit=step,
                    facetOffset=offset, **filters)
        if r is None:
            return json.loads(f.read_text(encoding="utf-8"))["counts"] if f.exists() else None
        got = (r.get("facets") or [{}])[0].get("counts", [])
        counts.update({c["name"]: int(c["count"]) for c in got})
        if len(got) < step:
            break
        offset += step
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"fetched": datetime.now(timezone.utc).isoformat(), "counts": counts}), encoding="utf-8")
    return counts


def build(settings=None, taxon: str = "moths", country: str | None = None, lat: float | None = None,
          lon: float | None = None, radius_km: float = 25, since: int | None = None,
          offline: bool = False) -> tuple[pd.DataFrame, dict]:
    """(one row per species: species, taxonKey, family, genus, gbif_records, check), and how it was made."""
    bb = gbif.Backbone(settings, offline=offline)
    name = GROUPS.get(str(taxon).lower(), taxon)
    higher = bb.match(name)
    if not higher:
        raise SystemExit(f"GBIF doesn't know '{name}' (or can't be reached)")
    if lat is not None and lon is not None:
        area, where = {"geoDistance": f"{lat},{lon},{radius_km:g}km"}, f"within {radius_km:g} km of {lat}, {lon}"
    elif country:
        iso2 = bb.iso2(country)
        if not iso2:
            raise SystemExit(f"GBIF doesn't know the country '{country}'")
        area, where = {"country": iso2}, bb.country_name(iso2) or country
    else:
        raise SystemExit("Give --country, or --lat and --lon (with --radius-km)")
    counts = area_counts(bb, area, higher["key"], since)
    if counts is None:
        raise SystemExit("Couldn't reach GBIF, and nothing is cached for this place yet")
    rows = []
    with ThreadPoolExecutor(bb.workers) as ex:
        for (k, n), rec in zip(counts.items(), ex.map(bb.taxon, list(counts))):
            if not rec:
                continue
            rows.append({"species": rec.get("species") or rec.get("canonicalName") or gbif.norm(rec.get("scientificName", "")),
                         "taxonKey": int(k), "family": rec.get("family") or "", "genus": rec.get("genus") or "",
                         "gbif_records": int(n),
                         "check": f"only {n} GBIF record{'s' if n != 1 else ''} here" if n < FEW else ""})
    bb.save()
    out = pd.DataFrame(rows, columns=["species", "taxonKey", "family", "genus", "gbif_records", "check"])
    out = out.sort_values(["family", "species"]).reset_index(drop=True)
    about = {"made": date.today().isoformat(), "where": where, "taxon": name, "since": since,
             "species": len(out), "few_records": int((out["check"] != "").sum()),
             "filters": "occurrenceStatus=PRESENT, no geospatial issues, no fossils" + (f", records from {since} on" if since else ""),
             "source": f"{gbif.API}occurrence/search?taxonKey={higher['key']}&facet=speciesKey&"
                       + "&".join(f"{k}={v}" for k, v in area.items()),
             "caution": gbif.CAUTION.replace(" (--species-list)", ""),
             "cite": f"GBIF.org ({date.today().isoformat()}) GBIF Occurrence Search https://www.gbif.org/occurrence/search. "
                     "For a publication, make a GBIF download with the same query and cite its DOI."}
    return out, about


def run(args, settings) -> None:
    out_path = Path(args.out or "species_list.csv")
    table, about = build(settings, taxon=args.taxon, country=args.country, lat=args.lat, lon=args.lon,
                         radius_km=args.radius_km, since=args.since, offline=args.offline)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(out_path, index=False)
    out_path.with_suffix(".json").write_text(json.dumps(about, indent=1), encoding="utf-8")
    print(f"{len(table)} species of {about['taxon']} with GBIF records {about['where']} -> {out_path}")
    print(f"  {about['few_records']} with fewer than {FEW} records (column 'check')")
    if len(table) < SHORT:
        print(f"\nOnly {len(table)} species: this place has few records on GBIF, so the list will miss many. Try "
              + ("a bigger --radius-km (e.g. 50), the whole --country, " if args.lat is not None else "")
              + "leaving out --since, and above all a published checklist for the region.")
    print(f"\nNOTE: {about['caution']}")
    print(f"Use it, once checked: cehbio run ... --set species_list={out_path}")


def add_command(sub, common) -> None:
    import argparse
    p = sub.add_parser("species-list", parents=[common], help="the species GBIF has records of in a country or near a site",
                       description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--taxon", default="moths", help="birds, bats or moths (default), or any GBIF group, e.g. Insecta")
    p.add_argument("--country", help="e.g. 'Costa Rica'")
    p.add_argument("--lat", type=float, help="instead of a country: a site...")
    p.add_argument("--lon", type=float)
    p.add_argument("--radius-km", type=float, default=25, help="...and the distance around it (default 25)")
    p.add_argument("--since", type=int, metavar="YEAR", help="only records from this year on, e.g. 2000")
    p.add_argument("--offline", action="store_true", help="use only what's cached")
    p.add_argument("--out", help="the CSV to write (default species_list.csv)")
    p.set_defaults(func=lambda a: run(a, __import__("ceh_biomonitoring.cli", fromlist=["_settings"])._settings(a)))
