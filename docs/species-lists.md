# Species lists

A list of the species that could be at your site makes a pipeline's results better. Given a list (`--set species_list=<file>`), the moth model only chooses its guesses from listed species, BirdNET, Perch and the bats pipeline flag species that aren't listed (kept, with `in_species_list` = False, and left out of reports until an expert confirms them), and experts label from the same list.

`cehbio species-list` makes a first version: the species GBIF has records of in a country, or near a site.

> ⚠️ **This is a starting point, not a checklist.** GBIF records include misidentified, old, vagrant and introduced species, and they miss species nobody has recorded or shared, which matters most in poorly recorded places. **Where a national or regional checklist exists, use it instead.** Either way, have someone who knows the local fauna go through the list before you give it to a pipeline or to experts.

## Make one

```bash
# a whole country
cehbio species-list --taxon moths --country "Costa Rica" --out costa_rica_moths.csv

# near a site: records within 25 km (change it with --radius-km), from 2015 on
cehbio species-list --taxon birds --lat 51.60 --lon -1.12 --since 2015 --out site_birds.csv
```

`--taxon` is `birds`, `bats` or `moths` (the default), or any group GBIF knows, e.g. `Insecta`. Only records marked present, with no location problems GBIF has flagged, and not fossils, are counted. `--since` keeps only recent records: old records include species no longer there.

It writes:

| File | What's in it |
|---|---|
| `<name>.csv` | one row per species: `species`, `taxonKey` (GBIF), `family`, `genus`, `gbif_records` (records there), `check` |
| `<name>.json` | when and how it was made: the place, the group, the filters, the GBIF query, the warning and what to cite |

The `check` column marks species with fewer than 5 GBIF records there. They might be real but rarely recorded, or vagrants, or misidentifications: look at them first.

What GBIF sends is cached for 6 months, so you can make the list again offline (`--offline`).

## Check it, then use it

1. **Go through the list** with someone who knows the local fauna. Remove species that shouldn't be there, starting with the `check` column, and add any that are missing. If there's a national or regional checklist, compare against it.
2. **Give it to a pipeline:**
   ```bash
   cehbio run images ... --set species_list=costa_rica_moths.csv
   ```
   The same file works with `birds`, `bats` and `images`. Each pipeline's guide says what it does with the list ([Birds](birds.md), [Bats](bats.md), [Images](images.md#settings)).
3. **Give it to experts** labelling a sample: `cehbio validate ... --species-list costa_rica_moths.csv` ([Manual validation](validation.md)).

For moth photos you can also choose how the list is used (`species_list_action`: `remove`, the default, or `reweight`, which lets a species missing from the list still be named when the model is very sure), and change the list after a run with `cehbio apply-list` ([Images](images.md#species-lists-remove-or-reweight)).

Any CSV with a `species` column of scientific names works as a list, so you can also use a checklist you already have. A list can also have a `month` column, so each recording or photo uses its own month's species, and a `likelihood` column marking a species `unlikely` in a month (see the pipeline guides).

## Places with few records

In poorly recorded places, such as much of the tropics and small islands, a GBIF list can be very short and miss many species. Try the whole `--country` instead of a site, or a bigger `--radius-km`, leave out `--since`, and look for a published checklist for the region. Records are also uneven within a country: they cluster around towns, nature reserves and research stations.

## Citing

For a publication, make a GBIF download with the same query (in the `.json` file) and cite its DOI.
