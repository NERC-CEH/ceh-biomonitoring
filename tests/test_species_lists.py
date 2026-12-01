"""cehbio species-list: the species GBIF has records of in a country or near a site (no internet needed)."""
from __future__ import annotations

import pytest

from ceh_biomonitoring import specieslist as SL
from ceh_biomonitoring.validation import gbif

TAXA = {
    797: {"key": 797, "canonicalName": "Lepidoptera", "rank": "ORDER"},
    1: {"key": 1, "canonicalName": "Agrius convolvuli", "species": "Agrius convolvuli", "family": "Sphingidae", "genus": "Agrius"},
    2: {"key": 2, "canonicalName": "Utetheisa ornatrix", "species": "Utetheisa ornatrix", "family": "Erebidae", "genus": "Utetheisa"},
    3: {"key": 3, "canonicalName": "Rare vagrans", "species": "Rare vagrans", "family": "Erebidae", "genus": "Rare"},
}
COUNTS = {"1": 70, "2": 120, "3": 1}


@pytest.fixture
def asked(tmp_path, monkeypatch):
    monkeypatch.setattr(gbif, "cache_dir", lambda settings=None: tmp_path / "cache")
    by_name = {t["canonicalName"]: k for k, t in TAXA.items()}
    seen = []

    def get(self, path, **p):
        if path == "species/match":
            k = by_name.get(p["name"])
            return {"usageKey": k, "matchType": "EXACT", "confidence": 99} if k else {"matchType": "NONE"}
        if path.startswith("species/"):
            t = TAXA.get(int(path.split("/")[1]))
            return dict(t, datasetKey=gbif.BACKBONE) if t else None
        if path == "enumeration/country":
            return [{"iso2": "AI", "iso3": "AIA", "title": "Anguilla", "enumName": "ANGUILLA"}]
        if path == "occurrence/search":
            seen.append(p)
            got = [{"name": k, "count": v} for k, v in COUNTS.items()]
            return {"facets": [{"counts": got[p["facetOffset"]:]}]}
        return None
    monkeypatch.setattr(gbif.Backbone, "_get", get)
    return seen


def test_country_list_with_record_counts_and_caution(asked):
    t, about = SL.build(taxon="moths", country="Anguilla")
    row = t.set_index("species")
    assert set(row.index) == {"Agrius convolvuli", "Utetheisa ornatrix", "Rare vagrans"}
    assert row.loc["Utetheisa ornatrix", "gbif_records"] == 120 and row.loc["Utetheisa ornatrix", "check"] == ""
    assert row.loc["Rare vagrans", "check"] == "only 1 GBIF record here" and about["few_records"] == 1
    assert "starting point, not a checklist" in about["caution"] and "--species-list" not in about["caution"]
    q = asked[0]
    assert q["country"] == "AI" and q["occurrenceStatus"] == "PRESENT" and q["hasGeospatialIssue"] == "false"
    assert "FOSSIL_SPECIMEN" not in q["basisOfRecord"]
    assert list(t.columns) == ["species", "taxonKey", "family", "genus", "gbif_records", "check"]   # no months


def test_site_list_and_since(asked):
    _, about = SL.build(taxon="Lepidoptera", lat=18.2, lon=-63.05, radius_km=20, since=1990)
    assert asked[0]["geoDistance"] == "18.2,-63.05,20km" and asked[0]["year"].startswith("1990,")
    assert about["where"].startswith("within 20 km")


def test_a_plugin_command_replaces_the_built_in_one(monkeypatch):
    """UKCEH's in-house plug-in has a fuller species-list: it takes over the name."""
    from ceh_biomonitoring import cli

    class EP:
        name = "species-list"

        @staticmethod
        def load():
            def add(sub, common):
                sub.add_parser("species-list", parents=[common], help="fuller").set_defaults(func=lambda a: "plugin")
            return add
    monkeypatch.setattr(cli.metadata, "entry_points", lambda group: [EP])
    ap = cli.build_parser()
    a = ap.parse_args(["species-list"])
    assert a.func(a) == "plugin"
    sub = next(x for x in ap._actions if hasattr(x, "_name_parser_map"))
    assert [c.dest for c in sub._choices_actions].count("species-list") == 1
