# Images: moths and other insects in light-trap photos

Finds insects in photos from automated light traps, such as **AMI traps** and **LepiSense / AMI-mini** units. It says whether each one is a moth, which insect order it belongs to and, for moths, suggests the species. It then follows the same insect from photo to photo through the night, so one moth sitting on the screen for an hour is counted once, not thirty times.

> ⚠️ **These models are still in development and far from perfect.** Treat every result as a suggestion. Detection misses some insects and picks up some things that aren't insects, and species suggestions are often wrong, especially for small, worn or unusual moths, and for species the model has seen few photos of. **Have identifications checked by an expert before relying on them.**

## What it does to each photo

1. **Finds insects** with the [flat-bug](https://github.com/darsa-group/flat-bug) detector. Boxes scoring below `box_threshold` are left out.
2. **Leaves out known clutter**: the [ring light](#ring-lights-found-for-you-every-night) of LepiSense and AMI-mini units (found in the photos), your [mask](#masks-other-things-always-in-view) and your [own filters](#your-own-filters-eg-geckos).
3. **Keeps the best boxes**, at most `max_crops_per_image` (default 100) per photo, by detector score. Photos with more, e.g. during a beetle emergence, record how many were left out.
4. **Moth or not:** `moth-vs-nonmoth-v1`.
5. **Order:** `insect-order-v2`, 16 groups, e.g. *Lepidoptera Macros*, *Coleoptera*, *Diptera Tipulidae*, *Vegetation*.
6. **Species**, for moths and Lepidoptera only, in [one of two ways](#two-ways-to-name-the-species): your region's species model (the default), or the hierarchical approach (one worldwide moth model, your species list, and a name only as far as it can be trusted). Either way you get the top 5 guesses with scores.
7. **Tracking:** the same insect followed from photo to photo, as a track ([two ways](#tracking-two-ways)).

Photos are processed **one night at a time, in time order**. Photos taken before noon count as the previous night.

## Install

Step by step from install to report: [the moths walkthrough](walkthroughs/moths.md).

```bash
./install.sh images
```

It needs PyTorch. A GPU makes it much faster (on a cluster with GPUs it goes to them automatically), but it also works on a laptop for small tests. The models (up to about 700 MB for one region) download the first time they're used and are checked against their published checksums.

**The newest models are always used**, unless you choose one: run `cehbio models` to see them (`*` marks the newest). Run `cehbio update` now and then: it gets the newest model list, packages and models. Every result records exactly which models and versions made it.

## Run

```bash
cehbio models                               # the models, and which regions have species models
cehbio run images --folder E:/trap_photos --project farm1 --deployment farm1-2026 --device lepisense --set region=uk --max-files 50
```

- `--set region=...`: which species model to use, e.g. `uk`, `thailand`, `costa-rica`, `japan`. Run `cehbio models` for the full list. Without a region you still get detection, moth/non-moth and order.
- `--device`: `ami-trap` or `lepisense`, so photos get their date and time. See [Recorders and file names](recorders.md).
- Start with `--max-files 50` to check everything works.
- `--project`: the folder the results go in (see [Running and results](running.md#your-results-folder)).

### Settings

| Setting | Default | Meaning |
|---|---|---|
| `region` | (none) | species model for this region (`cehbio models`) |
| `species_model` | | or name a species model exactly |
| `species_approach` | `country` | `country` = your region's species model; `hierarchical` = the worldwide model (MAMBO v3) with your species list, reporting species, genus or family ([see below](#two-ways-to-name-the-species)) |
| `species_extra_views` | `auto` (on) | hierarchical: look at each crop several times, slightly turned, and average. More accurate, about 3 times slower: `off` on a laptop |
| `report_score` | `0.8` | hierarchical: name the species at this score or more, otherwise the genus, then the family, otherwise just "moth" |
| `country_pack` | `auto` | hierarchical: a [country pack](#country-packs) to use (`auto` = the one for your `region`, if installed; `none` = don't) |
| `look_alikes` | `no` | hierarchical, with a country pack: `yes` = report species the experts' photos show get mixed up as one [look-alike group](#look-alike-groups) ("A / B") rather than the family |
| `box_threshold` | `0.2` | detector score below this: not an insect |
| `max_crops_per_image` | `100` | keep at most this many boxes per photo, the highest-scoring |
| `top_n` | `5` | species guesses per insect |
| `species_list` | | a CSV with a `species` column (and optionally `month`, so each photo uses its own month's species), e.g. moths recorded near the site: guesses are chosen only from these (scores stay the model's own). Use a national or regional checklist where you can: a list made from GBIF records is a starting point and needs checking by someone who knows the local moths |
| | | **Make a first version with `cehbio species-list --taxon moths`**: the moths GBIF has records of in your country or near your site, with a `check` column for species with few records. A starting point: check it before you use it. See [Species lists](species-lists.md) |
| `species_list_unlikely` | `flag` | species the list marks `unlikely` in a month (a `likelihood` column) can still be guessed; `rank_1_unlikely_this_month` says when the top guess is one. `remove` leaves them out |
| `species_list_action` | `remove` (`reweight` for hierarchical) | how the list is used: `remove` = only species on the list can be guessed; `reweight` = every species can still be guessed, but scores are weighted by the list ([see below](#species-lists-remove-or-reweight)) |
| `species_list_weights` | `1,0.5,0.1` (`1,0.5,0.01` for hierarchical) | `reweight`: the weight for a species expected that month, on the list but not expected that month, and not on the list |
| `species_sure_score` | | a score you chose from expert checks: adds `species_sure` and `track_species_sure` (True when the score is at least this). Below it, have the species checked or report the insect at genus or family |
| `keep_guesses` | `50` | the model's own top guesses kept for each insect, before any list, so you can [change the list later](#change-the-species-list-after-a-run) without running again. `0` = don't keep them |
| `ring_light` | `auto` with `--device lepisense`, otherwise off | find the ring light in each night's photos and remove boxes on it (see below); or a `<deployment>_ring_light.json` to use; `""` = off |
| `ring_light_action` | `remove` | `flag` keeps boxes on the ring, marked in `masked_as` (they're still left out of labelling) |
| `mask` | | mask image of areas to ignore (see below) |
| `mask_overlap` | `0.5` | ignore a box when at least this much of it is in the masked area |
| `filters` | | your filter file(s) (see below) |
| `save_crops` | `false` | also save every crop as a `.jpg` |
| `save_outlines` | `false` | each insect's outline, area, length and width, for biomass (see below) |
| `save_overlays` | `false` | flat-bug's overlay of each photo, with every insect's outline drawn on |
| `pixels_per_mm` | AMI trap 10.5, LepiSense 9.6 | the camera's scale: outline sizes also in mm and mm² |
| `detector_score_threshold` | flat-bug's (0.2) | flat-bug's own cut-off: lower finds fainter insects (see pale moths) |
| `detector_min_size` | flat-bug's (32) | smallest insect reported, in pixels (square root of the box area) |
| `enhance_contrast` | `false` | boost contrast for detection only (see pale moths) |
| `detector_precision` | `float32` | `float16` is faster on a GPU but was seen to lose faint insects |
| `mask_site` | | with a `masks.json` of several sites: which one (otherwise the photo's folder name) |
| `detector`, `binary_model`, `order_model` | `latest` | which model for each step (`cehbio models`) |
| `tracking` | `simple` | `simple` (as before) or `careful`: see [Tracking: two ways](#tracking-two-ways) |
| `track_cost_threshold` | `1.0` | simple tracking: how similar two crops must be to join a track (lower = stricter) |
| `tracking_max_missed` | `2` | careful tracking: photos an insect can be missed in and keep its track |
| `tracking_max_move` | `1.0` | careful tracking: how far an insect can move between photos, in body lengths |
| `device` | `auto` | `cuda` (GPU), `cpu` or `auto` |
| `deployment_name`, `lat`, `lon` | | written into every row, if you give them |

## Ring lights: found for you, every night

LepiSense and AMI-mini units have a ring light in every photo: a dark housing, a bright LED board inside it, and a screw on each side. The detector keeps boxing them. They also move a little whenever a unit is moved or knocked, so one mask doesn't fit a whole season.

**With `--device lepisense` you don't need to do anything.** For each night, the pipeline:

1. looks at 5 photos spread through the night and finds the ring in each. It works on grey, foggy nights too;
2. takes the middle of those as the night's ring. A night where it can't be seen uses the nearest night's;
3. removes only boxes **on the ring**:
   - the housing boxed whole;
   - anything centred well inside the ring (parts of the LED board);
   - small boxes on one of the two screws.

   Insects sitting elsewhere on the ring, or anywhere else, are kept.

**Check it.** Each run writes two files in its results folder:

| File | What's in it |
|---|---|
| `<deployment>_ring_light_preview.jpg` | up to 12 nights, with the ring and screws in red, boxes removed in red, boxes kept in green |
| `<deployment>_ring_light.json` | where the ring was each night, and whether it was found that night or taken from another |

**If a night is wrong,** correct it in the `.json` file. Then run again with `--set ring_light=<that file>`, in a new deployment folder. You can also give one ring for every night: `{"x": 1300, "y": 700, "r": 316}`.

**Try it before a run** on a few of your photos:

```bash
cehbio mask rings --image E:/trap_photos/night1 --out ring_check.jpg
```

Every photo records how many boxes were on the ring (`n_boxes_ring_light`). `--set ring_light_action=flag` keeps them instead, marked `ring light`, `light board` or `screw` in the `masked_as` column. Labelling always leaves them out. `--set ring_light=""` switches it off.

The rules were set and checked by eye on UKCEH LepiSense deployments in 2026, where the ring was found directly on 182 of 185 nights. Look at the preview for your own units.

**With only a few photos a night** (a short test, or a timer set to one photo an hour), the ring may not be found on any night. The run then says `WARNING: the ring light wasn't found` and boxes on it are kept. Cover it with a [mask](#masks-other-things-always-in-view) (circles work well, see below) or give its position with `--set ring_light=<file.json>`.

## Masks: other things always in view

Anything else that is in every photo, such as part of the camera rig or a label, can be left out with a **mask**. It's a black-and-white image the same shape as your photos: **black = ignore, white = keep**. Make one per camera set-up. The easiest way:

```bash
# 1. a short test run without a mask
cehbio run images --folder E:/trap_photos --project farm1 --deployment farm1-test --device lepisense --max-files 300

# 2. let it find the places detected in photo after photo
cehbio mask suggest --detections ~/ceh-biomonitoring-results/images/farm1/farm1-test/farm1-test_detections.parquet \
                    --image E:/trap_photos/one_photo.jpg --out masks/farm1.png
```

This writes `masks/farm1.png`, plus `masks/farm1_preview.jpg` showing the ignored area in red over your photo. **Always look at the preview.** If it covers too much or too little, change `--min-fraction`: the default 0.2 means "detected in at least 20% of photos".

Or draw it yourself by clicking round each area. This needs a screen, so it won't work on a cluster without one:

```bash
cehbio mask draw --image E:/trap_photos/one_photo.jpg --out masks/farm1.png
```

Then use it:

```bash
cehbio run images --folder E:/trap_photos --project farm1 --deployment farm1-2026 --device lepisense --set region=uk --set mask=masks/farm1.png
```

**Or describe the mask as circles** in a `.json` file. That's handy for a ring light, whose housing and screws are round:

```json
{"image_size": [2592, 1944],
 "circles": [{"label": "light housing", "x": 1207, "y": 649, "r": 316},
             {"label": "left screw", "x": 872, "y": 649, "r": 55}]}
```

A box is ignored when its centre is inside a circle. One file can hold several sites, `{"site-a": {...}, "site-b": {...}}`. Each photo then uses the entry named after its folder, or the one you give with `--set mask_site=site-a`.

Every photo records how many boxes the mask removed (`n_boxes_masked`).

## Insect outlines and biomass

flat-bug outlines every insect, not just a box around it. Switch on `save_outlines` to keep them:

```bash
cehbio run images ... --set save_outlines=true --set save_overlays=true --set pixels_per_mm=12.5
```

Every crop then gets:

| Column | Meaning |
|---|---|
| `outline_area_px` (`_mm2`) | area inside the outline |
| `outline_length_px` (`_mm`) | body length: the long side of the smallest rectangle around the outline, whichever way the insect points |
| `outline_width_px` (`_mm`) | the short side of that rectangle |
| `outline` | the outline's points, `[[x, y], ...]`, in photo pixels |

These are the usual inputs for length-weight or area-weight equations to estimate biomass. `save_overlays` saves flat-bug's own picture of each photo, with the outlines drawn on, to `working/chunks/*_keep/overlays/`, so you can check them.

**`pixels_per_mm`:** the AMI trap and LepiSense device settings give a typical scale (10.5 and 9.6 pixels per mm). It varies across the sheet, more on the AMI trap, so sizes are approximate. For your own set-up, photograph a ruler on the sheet with the same camera, divide a measured distance in pixels by its length in mm, and give it with `--set pixels_per_mm=...`.

## Pale moths

Pale moths on a white sheet have little contrast, so the detector may miss them or give them low scores. The detector already runs at full precision (`detector_precision=float32`): in UKCEH tests, half precision sometimes lost faint insects. Three more settings can help. **Test them on photos where you know pale moths are present before using them for real**, because each also finds more things that aren't insects:

| Setting | Try | What it does |
|---|---|---|
| `detector_score_threshold` + `box_threshold` | `0.1` and `0.1` | keeps fainter, lower-scoring detections (both cut-offs must be lowered) |
| `detector_min_size` | `16` | reports smaller insects (flat-bug normally ignores anything under 32 px across) |
| `enhance_contrast` | `true` | the detector sees a contrast-boosted copy of each photo; crops and classification still use the original |

Compare `n_boxes_detected` per photo with and without them, and look at the overlays (`save_overlays=true`).

## Your own filters, e.g. geckos

Some things the models were never trained on turn up again and again: geckos hunting on the screen, snails, leaves. Write rules for them in a YAML file and use it with `--set filters=my_filters.yml`:

```yaml
filters:
  - name: gecko
    stage: detection        # when to check: detection | order | species
    action: flag            # flag (keep, but name the rule in the 'filters' column) | remove
    when:                   # all conditions must be true
      relative_area_min: 0.02     # at least 2% of the photo
      aspect_min: 2.5             # long and thin

  - name: snail
    stage: order
    action: flag
    when:
      relative_area_min: 0.005
      aspect_max: 1.3             # round
      order_name: [Coleoptera, Vegetation]

  - name: leaf
    stage: order
    action: remove
    when:
      order_name: [Vegetation]
      order_confidence_max: 1.0
```

| Condition | Meaning | Stages |
|---|---|---|
| `relative_area_min` / `relative_area_max` | box area as a fraction of the photo | all |
| `aspect_min` / `aspect_max` | long side ÷ short side of the box | all |
| `zone: [x0, y0, x1, y1]` | box centre inside this part of the photo (0 to 1, from the top left) | all |
| `box_score_max` | detector score at or below this | all |
| `filename_matches` | file name matches a [regular expression](https://docs.python.org/3/howto/regex.html), e.g. `"^ami-mini-"` | all |
| `class_name` | `moth` or `nonmoth` | order, species |
| `order_name` | one of these orders | order, species |
| `order_confidence_max` | order score at or below this | order, species |
| `species` | top species is one of these | species |
| `species_confidence_max` | top species score at or below this | species |

**Start with `action: flag`.** Check what a rule catches before switching to `remove`. Removed boxes can't be got back without re-running, though every photo records how many were removed (`n_boxes_removed_by_filters`). Rules checked at `stage: detection` save time, because removed boxes are never classified.

## Two ways to name the species

| | **Country model** (the default) | **Hierarchical** (`--set species_approach=hierarchical`) |
|---|---|---|
| The model | one trained for your region (`cehbio models`), e.g. about 1,000 UK species | **MAMBO v3**, one model for about 12,600 moth and butterfly species worldwide |
| Your species list | optional | strongly recommended: it is how the model knows where it is |
| What you get | the top 5 species, always named to species | the same top 5, **plus a name only as far as it can be trusted**: species, else genus, else family, else just "moth" (`report_name`, `report_level`) |
| Speed | faster | slower, about 3 times more again with extra views (on by default) |
| Licence | non-commercial (CC BY-NC 4.0) | non-commercial, share-alike (CC BY-NC-SA 4.0) |

**How much difference does it make?** We tested both on about 3,000 expert-checked moth photos from UK light traps (summer 2026). How often the top species guess was right (rounded):

| | No species list | With a species list for the site |
|---|---|---|
| Country model (UK) | about 25% | about 30% |
| Hierarchical (MAMBO v3) | about 65% | about 80% |
| Hierarchical, with extra views | | about 90% |

These are photos of real traps: worn, blurred and half-hidden moths included. Your own numbers will differ with your traps, region and list, so check a sample with an expert either way ([Manual validation](validation.md)).

**Why choose the hierarchical approach?** It names far more moths right, and it says when it can't: a moth it isn't sure of is reported at genus or family rather than given a wrong species name. Use it for new work, and wherever a species list exists.

**Why keep the country model?** It is faster (it suits large runs on a laptop), it is what earlier results used (keep it to compare like with like), and it still works where you have no species list at all. Results from the two approaches shouldn't be mixed in one analysis.

```bash
cehbio run images ... --set region=uk --set species_approach=hierarchical --set species_list=my_moths.csv
cehbio run images ... --set species_approach=hierarchical --set species_extra_views=off      # a laptop: faster
```

How the hierarchical approach works:

1. **Worldwide model.** MAMBO v3 scores every crop against all its species. With extra views it looks at each crop several times, slightly turned, and averages.
2. **Species list.** Scores are reweighted by your list (1 for expected that month, 0.5 for on the list, 0.01 for not on the list), so a species missing from the list can still be named when the photo is clear.
3. **Up the tree.** A genus's score is the sum of its species' scores, and a family's the sum of its genera. Two look-alike species may share a score of 0.5 each, but their genus is then 1.0.
4. **Report.** The species is named if its score is at least `report_score` (0.8), otherwise the genus, otherwise the family, otherwise "moth". Tracks get the same from all their photos together (`track_report_name`).
5. **Say why.** `report_why` (and `track_report_why`) says in plain words why the name stopped where it did, for example: "The top species, *Noctua comes*, scored 0.55 (species needs 0.8). The genus *Noctua* scored 0.93."

The usual species columns (`regional_species_rank_1_name` ... and `track_species`) are still there, so everything else (reports, `apply-list`, validation) works as before.

## Country packs

A country pack adds what a country's experts know to the hierarchical approach. It is made from expert-checked photos from that country's traps, so packs can only be made where experts have labelled enough photos. A pack has:

- **a reference bank**: each new crop is compared with the expert-checked crops that look most like it, and their names are mixed with the model's scores. This names species the model was never trained on, including morphospecies (e.g. *Xestia sp. A*);
- **a "new species?" check**: a crop unlike anything in the bank gets `possible_new_species` = True and is named no further than family;
- **report levels**: how far each species can be trusted, worked out from the expert labels with a reason for each (e.g. "only 4 expert-checked photos: genus");
- **look-alike groups** (used only if you ask, below);
- optionally, the country's species list, used when you don't give one.

### Report levels: why a species isn't named

`cehbio pack build` tests the pack honestly: each group of nights is named using only the other nights' photos, as if they were new. Then for each species it asks two questions:

- **Found:** when the moth really is this species, how often is it named right?
- **Sure:** when we give this name, how often is it really that species?

A species is named to species only if both are 80% or more. Otherwise the pack tries its genus, then its family, with the same two questions, and stops at the first that passes ("moth" if none does). A species with fewer than 10 expert-checked photos stops at genus, as does one in a genus the experts themselves mostly named only to genus.

The pack's `report_levels.csv` gives each species' level and the reason in full, with the numbers. In your results, `report_why` gives the short reason, for example: "The country pack names *X* no further than family: in the experts' photos it was named right only 51% of the time (often as *Y*)". So a family name isn't a failure: it is the most that can honestly be said.

### Look-alike groups

Some species are hard to tell apart in trap photos, but rarely confused with anything else. Normally they would drop to the family. With a look-alike group they can be named as the pair (or up to 4 species), which says much more. For example, "*Hoplodrina octogenaria* / *Hoplodrina blanda*" instead of "Noctuidae".

When a pack is made, each species that fails at species level is grouped with the species it is most often mixed up with (all of one family, each with 10 or more expert-checked photos: a group is meant to say more than the family), until the group passes the same two checks (found 80%+, sure 80%+). Groups that share a species are joined and checked again. A group that is the whole genus is left out, as the genus already says it.

Groups are **off unless you ask** for them, because a group is not a taxon: it won't match species lists, GBIF or most reports. Switch them on with:

```bash
cehbio run images ... --set species_approach=hierarchical --set look_alikes=yes
cehbio pack info uk                            # lists the pack's look-alike groups
```

A crop is named as a group only when its top species is in one and the group's scores together reach `report_score`. Then `report_level` is `group` and `report_name` is the group, e.g. "*A* / *B*". Packs made before groups existed have none: make them again with `cehbio pack build`.

### Make your own pack

A pack is used automatically when one is installed for your `region`. To make one from your own expert labels (a CSV with `label`, `rank` and `crop_path`, one row per crop; optionally `genus`, `family`, `site`, `night`):

```bash
cehbio pack build my_labels.csv --name myregion --out packs/myregion
cehbio run images ... --set species_approach=hierarchical --set country_pack=packs/myregion
cehbio pack info packs/myregion                # what it is and what made it
```

Making a pack runs the species model on every crop, which can take hours without a GPU. Add `--cache packs/myregion-cache.npz` to keep the model's results: making the pack again from the same labels (for example, after changing a setting) then takes minutes, not hours.

## How well does it work on your moths?

If experts have named some of your crops, test the species step on them: it runs once, then reports how often the top guess was right without your species list and with it, and (hierarchical) how far each name went and how often it was right at that level. The labels file is the same as for `cehbio pack build`.

```bash
cehbio benchmark images my_labels.csv --out bench/uk-model --set region=uk --set species_list=my_moths.csv
cehbio benchmark images my_labels.csv --out bench/hierarchical --set species_approach=hierarchical --set species_list=my_moths.csv
```

Each writes `summary.csv` (the table it prints) and `crops.csv` (every crop: the expert's name, the guesses, the report). Test only on photos the model and any country pack have never seen: a pack made from the same photos looks far better than it is (the benchmark warns when that seems to be the case).

A pack only works with the model and extra-views setting that made it (`cehbio pack build --extra-views off` for one to use with extra views off). Packs hold experts' work: share them only as those experts agree.

## Species lists: remove or reweight

A species list helps the model in two ways: it stops it naming moths that don't live there, and it settles close calls in favour of species that do. There are two ways to use one:

- **`remove`** (the default): only species on the list can be guessed. Simple, but a species missing from the list can never be named, however clear the photo. Lists made from records miss a lot: rarely recorded species (many micro-moths), migrants and new arrivals.
- **`reweight`**: every species can still be guessed, but each score is multiplied by a weight and then rescaled so the scores add up to 1. By default the weights are 1 for a species expected that month, 0.5 for one on the list but not expected that month, and 0.1 for one not on the list. A species not on the list can still come top, but only when the model is much surer of it than of any listed species.

```bash
cehbio run images ... --set species_list=my_moths.csv --set species_list_action=reweight
```

With `reweight`, the `regional_species_rank_..._confidence` columns are the weighted scores, not the model's own. Either way, the wider and better your list, the more it helps: check it with someone who knows the local moths ([Species lists](species-lists.md)).

## Change the species list after a run

Each run keeps the model's own top 50 guesses for every insect, before any list (in `working/<deployment>_species_guesses.parquet`). So you can try another list, or none, in seconds, without running the models again:

```bash
cehbio apply-list images --folder E:/trap_photos --project farm1 --deployment trap-1 --species-list better_list.csv
cehbio apply-list images ... --species-list better_list.csv --action reweight
cehbio apply-list images ... --species-list none          # back to the model's own guesses
```

It rewrites the species columns of the results (the species guesses, `track_species`, `rank_1_unlikely_this_month` and `species_sure`) and notes what it did in `<deployment>_qa.json`. The scores can differ very slightly from a fresh run with the same list, because reweighting rescales over the 50 kept guesses rather than every species the model knows. If you combine the run again later, apply the list again too.

## How sure is the species?

Species scores are often too sure of themselves: a moth with a top score of 0.9 is not right 9 times in 10. A score is most often wrong for species the model saw few photos of while learning, look-alike species, worn or blurred moths, and insects that aren't moths. Have experts check a sample from your own sites (see [Manual validation](validation.md)), and use what they find to choose a score above which you trust a name. Set it with `--set species_sure_score=...`: insects at or above it get `species_sure` = True (and tracks `track_species_sure`), so they're easy to pick out. Report the rest at genus or family, or have them checked.

## Results

In your results folder, under `images/<project>/<deployment>/` (see [Your results folder](running.md#your-results-folder)):

| File | What's in it |
|---|---|
| `<deployment>_analysis_ready.parquet` | **start here**: one row per insect crop, plus one row per photo with nothing found, with its `track_id` |
| `<deployment>_tracks.parquet` | one row per track: start and end time, number of photos, the first crop's classification, and **one species for the whole track** (`track_species`) |
| `<deployment>_detections.parquet` | the same crops before tracking |
| `<deployment>_files.csv` | every photo and its status, including photos that couldn't be read. A photo whose file ends early (an SD-card error) is read as far as it goes and marked `photo_repaired`: the missing part comes out grey, so check any insects found near it |
| `PROGRESS.txt` | how far the run has got |
| `working/chunks/*_summary.json` | the exact models (with checksums), settings and package versions used |

The main columns:

| Column | Meaning |
|---|---|
| `image_path`, `image_datetime`, `recording_session` | the photo, when it was taken, and which night |
| `crop_status` | `crop_1`, `crop_2`, ... (the detector's numbering) or *No detections for this image.* |
| `x_min`, `y_min`, `x_max`, `y_max`, `box_score` | where the insect is, and how sure the detector is |
| `class_name`, `class_confidence` | moth or nonmoth |
| `order_name`, `order_confidence` | insect order |
| `regional_species_rank_1_name` ... `_5_name`, `..._confidence` | species guesses, best first |
| `track_id`, `tracking_decision` | which track the crop belongs to, and how it got there |
| `tracking_why`, `possible_same_as` | careful tracking only: why it joined a track or started a new one, in plain words; and an earlier track this may be the same insect as (counted separately: see below) |
| `track_species`, `track_species_score` | the species for the whole track, from all its photos (see below): use this rather than each photo's own guess |
| `species_sure`, `track_species_sure` | only with `species_sure_score`: the crop's top score, or the track's score, is at least that |
| `report_name`, `report_level`, `report_score` | hierarchical only: the name to report and how far it goes (`species`, `group` (a [look-alike group](#look-alike-groups), only with `look_alikes=yes`), `genus`, `family` or `moth`) |
| `report_why` | hierarchical only: why the name stopped there, in plain words |
| `track_report_name`, `track_report_level`, `track_report_score`, `track_report_why` | hierarchical only: the same for the whole track: **report these** |
| `possible_new_species` | with a country pack: unlike any expert-checked photo in the pack, so possibly a species it doesn't hold |
| `previous_image`, `best_match_crop`, `total_cost` | its best match in the previous photo |
| `filters` | names of the filters it matched (flagged) |
| `n_boxes_detected`, `n_boxes_masked`, `n_boxes_removed_by_filters`, `n_boxes_over_cap` | what happened to the photo's boxes |
| `image_bluriness`, `crop_bluriness` | sharpness: low values are blurry |

**One species per track.** Each photo is identified on its own, so the same moth photographed several times can get different names (a new pose, blur, wings half open). `track_species` pools all the track's photos: each species' scores (top 5 guesses) are added up over the photos and divided by the number of photos, and the highest wins, so one odd photo is outvoted by the rest. In the tracks file, `track_species_agreement` is the share of photos whose own top guess agrees, and `track_species_names` is how many different top guesses there were: low agreement, many names or a low `track_species_score` mean the model is unsure about that insect, so check it or report it at genus or family.

**Counting insects:** count **tracks**, not crops. Many tracks are a single photo (`is_single_image_track`). With simple tracking, one insect missed in a photo or moving a lot may appear as several tracks, and two similar moths side by side may occasionally be joined. Careful tracking makes both less likely (see below).

## Tracking: two ways

| | **Simple** (the default) | **Careful** (`--set tracking=careful`) |
|---|---|---|
| Compares each insect with | the insects in the photo just before | every insect seen in the last 3 photos (`tracking_max_missed`) |
| Two insects in one track? | can happen: each picks its best match on its own | never: each photo's insects are matched one to one |
| Missed in a photo | starts again as a new insect (counted twice) | keeps its track |
| Insects that aren't moths | a new track in every photo | tracked by place and size |
| Looks | how alike the species model's answers are | the model's picture fingerprint, with a limit learnt from the run's own photos |
| Says why | `tracking_decision` | `tracking_why`, e.g. "Same insect as in photo X: moved 0.1 body lengths, 1.0x the size, looks the same (0.08; limit 0.22); 1 photo missed in between" |
| Same results as earlier runs | yes | no |

Both work with every species model (the country models and MAMBO), and careful tracking costs almost nothing extra.

**What careful tracking won't do: guess that a moth came back.** A moth that flies off and lands again somewhere else always starts a new track, because moths of one species can look identical, so there's no way to know. If the new track looks like one seen in the last 30 minutes, it gets `possible_same_as` = that track, and its `tracking_why` says so. Your counts stay cautious (the moth may be counted twice), and you can see where.

**Change a finished run's tracking** in seconds, without running the models again:

```bash
cehbio tracks redo --project farm1 --deployment trap-1 --set tracking=careful
cehbio tracks redo --project farm1 --deployment trap-1 --set tracking=simple       # back again
```

Careful tracking uses the fingerprints a run keeps when it was run with `tracking=careful` or `species_approach=hierarchical`. They are kept in the run's `working/` folder: about 4 KB per moth with a country model, so about 4 GB per million moths. Other runs are tracked by place and size only (it tells you).

**Check the tracking by eye.** `cehbio tracks review` compares the two ways on the same photos and makes a short clip (and a picture) of each place where they disagree, plus some where they agree, to catch mistakes both make. The two are shown side by side as "A" and "B", and which is which changes from clip to clip, so you can judge without knowing. Write your answer for each in `review.csv`, then score it:

```bash
cehbio tracks review --project farm1 --deployment trap-1          # the 3 busiest nights, 60 cases
cehbio tracks score ceh-biomonitoring-results/images/farm1/trap-1/tracking_review
```

The score says how often each way was right, and whether careful tracking's mistakes would count an insect twice or miss one.

## Models, licences and credits

The models, who made them, their licences and what to cite are listed on the [front page](../README.md#models-licences-and-acknowledgements). The **moth species models are non-commercial only**: the country models are CC BY-NC 4.0, and MAMBO v3 (the hierarchical approach) is CC BY-NC-SA 4.0 (non-commercial, and anything made from the model itself must be shared under the same licence). MAMBO v3 is by Asger Svenning and colleagues at Aarhus University ([model](https://huggingface.co/asgersvenning/MAMBO-v3), [code](https://github.com/asgersvenning/mini_trainer)); it downloads from Hugging Face the first time it is used.

Earlier models used for AMBER / INSPIRE results up to 2026 stay available by name (`insect-detector-flatbug-m`, `moth-vs-nonmoth-v1`). The earlier order model (`insect-order-v1`, 6 May 2024) is no longer offered: its licence for sharing isn't settled. `--set order_input=amber-300` still gives the old way of preparing crops for the order model.
