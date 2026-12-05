# Calibration: how far to trust the scores at your sites

A model's score doesn't mean the same thing everywhere. In one set of farm recordings, Perch scores of 10.9 or more were right only about half the time; on cleaner test recordings, the same setting was right about 90% of the time. So **set the cut-off for each project from its own expert checks**, and check that it holds up on sites it wasn't set on.

`cehbio validate calibrate` does this from the answers `cehbio validate collect` reads back. It works for any score: Perch, BirdNET, bats.

## Step by step

1. **Start cautious.** Until you have expert answers, treat results as provisional: use a high score, and don't compare numbers with other projects.
2. **Check a sample spread across the score range**, not just each species' best detections (those make low scores look worse than they are):

   ```bash
   cehbio validate sample birds --for model results/* --per-species 10 --project farm1
   cehbio validate prepare --project farm1
   #   ... the expert listens; put the sheet they send back in 3_answers/returned/ ...
   cehbio validate collect --project farm1
   ```

   About **200 clips** is a good first check: enough to set a cut-off (about 50 is the minimum) and for the add-on model below to start helping.
3. **Calibrate:**

   ```bash
   cehbio validate calibrate --project farm1 --describe device=song-meter habitat=farmland region=Wales season=2026-04/09
   ```

   It prints the score at which 80% of names are right (`--target 0.9` for 90%), and how that cut-off did when it was set without one site at a time and then tried on that site: the share of what it accepts that's right, and the share of the real detections it keeps. Notes tell you when there are too few answers, or when the held-out sites fall short of the target.
4. **Use it** on every detection:

   ```bash
   cehbio validate apply-calibration results/wood-1 results/wood-2 --calibration labelling/birds/farm1/4_calibration
   ```

   This writes `<deployment>_detections_calibrated.parquet`, with `above_cutoff` (and `p_right` with a model).
5. **Keep it.** The calibration folder says what it was made from (`--describe`: recorder, habitat, region, season, how clips were chosen). Keep each project's folder: a new project in similar conditions can start from the closest one, until it has answers of its own.

## The add-on model (Perch)

With `--model`, `calibrate` also fits a small "second opinion" for Perch. For each detection it gives a chance of being right, from:

- Perch's score;
- the pattern of its other scores (how far ahead of the next species, noise scores);
- Perch's embedding of the sound;
- how close the sound is to calls the expert confirmed or rejected for that species.

It needs Perch's saved scores (`--set save_scores=true` when you run birds) and **about 150 to 250 answers** before it does better than the cut-off. When it does, it keeps more of the real birds at the same accuracy.

```bash
cehbio validate calibrate --project farm1 --model --results results/wood-1 results/wood-2
```

It prints how well it tells right from wrong on held-out sites, next to the score alone (1 = perfectly, 0.5 = no better than chance).

**A model trained on one project doesn't carry over to another** (different recorders, habitats, years and ways of choosing clips). Train one for each project, from that project's answers.

## Files

| File | What's in it |
|---|---|
| `calibration.json` | the cut-off, how it held up on held-out sites, any warnings, your description, the toolkit version; with `--model`, the model's results too |
| `by_score.csv` | answers and % right in each score band, for a quick look |
| `verifier.joblib` | the add-on model (with `--model`) |
