# Walkthroughs: from install to report, step by step

Each walkthrough is a **one-stop shop**: everything from installing the toolkit to a finished report, for one group, in order, with an example you can copy. You don't need to read anything else first. The other guides go into more detail on each step, and are linked where they help.

| Walkthrough | Data | Pipeline |
|---|---|---|
| [**Birds**](birds.md) | audible recordings, e.g. AudioMoth or Song Meter, 24–48 kHz | BirdNET or Perch |
| [**Bats**](bats.md) | ultrasonic recordings, e.g. AudioMoth or Song Meter, 192–384 kHz | BatDetect2 |
| [**Moths**](moths.md) | light-trap photos, e.g. AMI traps, LepiSense / AMI-mini | insect detector, moth or not, insect order, moth species, tracking |

Every walkthrough follows the same steps:

1. **Install** the toolkit, once
2. **Try the example data**, to check it works
3. **Get your data ready**: file names, dates and times, and a sites file
4. **Make a species list** for your site, and check it
5. **Process** your data: a short test, then everything
6. **Look at the results**
7. **Have them checked by experts**
8. **Make a report**
9. **Make a video or soundscape** to share (optional)

## Before you start

- **A computer:** Windows, Mac or Linux. No admin rights, Python, conda or coding needed. A laptop is fine for a few nights of recordings or photos; for a whole season, a computer with a GPU (moths) or a cluster such as JASMIN is much faster (see [Running and results](../running.md)).
- **Space:** about 2 GB for the toolkit with one pipeline, up to about 8 GB with all of them, plus your results.
- **A terminal:** on Windows, **Windows PowerShell** from the Start menu; on a Mac, **Terminal**. You type each command and press Enter. Lines starting with `#` are notes: you don't type them.

**Words used:** a **project** is a set of sites that belong together (e.g. `my-woods`); a **deployment** is one device at one place for one survey (e.g. `wood-1`). Results are kept by project, then deployment.

## Sending your data to UKCEH instead?

If you're collecting data for a UKCEH project, you don't need to process it yourself: see [Setting up your sites](../setting-up-sites.md) and the [Upload guide](../upload-guide.md).
