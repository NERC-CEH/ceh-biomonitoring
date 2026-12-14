# Uploading your survey data to UKCEH

This guide is for partners who collect data with UKCEH's automated monitoring systems, such as AMI light traps, LepiSense units or acoustic recorders, and send it to UKCEH for processing. It explains how to upload your images or sound recordings to the UKCEH data store, step by step. You don't need any programming experience.

If anything goes wrong or you have a question, email **Alyssa Duffy** at [alyduf@ceh.ac.uk](mailto:alyduf@ceh.ac.uk).

**Use R?** You can do all of this from R instead, with nothing else to install: `cehbio_upload()`, `cehbio_deployments()` and `cehbio_request_deployment()` ask the same questions. See [Using the toolkit from R](r.md#upload-data-to-ukceh).

## What you need

- **Your own upload username and password.** UKCEH gives each person their own login (usually as a `credentials.json` file) when it has been agreed that UKCEH will process their data. Don't share it: each login sees **only the deployments UKCEH has given it**, plus any you ask for yourself, and can only upload to those. If you don't have one, email Alyssa Duffy at [alyduf@ceh.ac.uk](mailto:alyduf@ceh.ac.uk).
- **A deployment for each device**: one device at one site for one survey. See [Setting up your sites](setting-up-sites.md).
- **Your survey data**, such as an SD card or a folder on your computer. One upload covers one deployment, so keep each deployment's data in its own folder. Folders inside it are fine; they are searched too.
- **A computer** running Windows, macOS or Linux, with an internet connection.

You set up your computer once (Part 1). After that, every upload is Part 2.

---

## Part 1: Set up (once)

Nothing needs installing first, and you don't need administrator rights. The installer fetches everything the upload tool needs (including its own copy of Python) and keeps it in one folder, without changing anything else on your computer.

### 1. Get the installer

- Go to [github.com/NERC-CEH/ceh-biomonitoring](https://github.com/NERC-CEH/ceh-biomonitoring), click the green **Code** button, then **Download ZIP**, and unzip it (right-click the `.zip`, then **Extract All**).
- **If UKCEH sent you the partner upload pack** (a folder or a `.zip`), you can use that instead: unzip it the same way.

### 2. Run it

- **Windows:** double-click **`install-windows.bat`**. If it shows a menu of what to install, just press **Enter**: that installs the upload tool, which is all you need. If Windows says it protected your PC, click **More info**, then **Run anyway**.
- **Mac or Linux:** open **Terminal**, type `bash ` (with a space after it), drag the file **`install.sh`** into the Terminal window, and press Enter.

It takes a minute or two. When it says **Done**, close the window.

If your computer is managed by your organisation and it says programs are blocked, ask your IT team to allow the installer, or email us.

### 3. Check it worked

Open a **new** window: on Windows, **Windows PowerShell** (search for it in the Start menu); on a Mac or Linux, **Terminal**. Type:

```
cehbio --help
```

and press Enter. You should see a list of commands, including `upload`. You're ready.

---

## Part 2: Upload your data (every time)

### 1. Start the upload tool

Open **Windows PowerShell** (Windows) or **Terminal** (Mac/Linux) and type:

```
cehbio upload
```

You don't need to be in any particular folder.

### 2. Answer the questions

The tool asks you, one at a time:

| Question | What to enter |
|---|---|
| **Upload service username** and **password** | The ones UKCEH gave you. The password stays hidden as you type, which is normal. |
| **Your full name** | So we know who sent the data. |
| **Country** | Type the number next to your country. `Test` is only for trying the tool out. |
| **Deployment** | Type the number next to your site and camera or recorder. If yours isn't listed, stop and email us. |
| **What are you uploading?** | `snapshot_images` for trap photos (`.jpg`), `audible_recordings` for normal sound recordings (`.wav`), `ultrasound_recordings` for bat recordings (`.wav`). |
| **Folder with the files** | The folder or SD card with this deployment's data, e.g. `E:\` or `C:\Users\you\Desktop\site1`. |

**A card with both audible and bat recordings** (e.g. `audio` and `ultrasonic` folders) can be given whole: the tool reads each recording's sample rate and uploads only the kind you chose (up to 96 kHz counts as audible, higher as ultrasound). It says how many it left out. Then upload again, choosing the other type.

**Tip for the folder:** on Windows, you can drag the folder from File Explorer into the PowerShell window to paste its path. On a Mac, drag it into Terminal. Quotation marks around the path are fine.

### 3. Try a test first

The tool asks: **"Try 10 random files first as a test?"** For your first upload of a deployment, type `yes`. It then uploads only 10 files, so you can check everything works before the full upload. Afterwards, run `cehbio upload` again and answer `no` to do the rest; the 10 test files are skipped.

### 4. Check the summary and start

Before uploading, the tool shows a summary:

```
  Name:        Your Name
  Destination: <country> / <deployment> / snapshot_images
  Files:       5321 from E:\
  Log:         ...
```

**Check the number of files.** It should match roughly what you expect from that deployment. If it is much bigger, you may have chosen a folder that contains other data; if it is 0 or very small, see [Problems and questions](#problems-and-questions).

If everything looks right, type `yes` to start. The tool shows its progress as it goes, for example `100 of 5321 files: 92 uploaded, 8 to try again`:

- **uploaded:** sent to UKCEH
- **already there:** UKCEH already has this file, so it was skipped
- **to try again:** it didn't go through this time (usually a dropped connection). The tool tries it again at the end

### 5. When it finishes

If some files didn't go through, the tool tries them again by itself, one at a time, before it finishes. Then it says how many were uploaded, already there and failed, or "Everything is uploaded."

**If any still failed, run `cehbio upload` again later with the same answers.** Nothing is lost, and only those files are tried. It also says why they failed, in plain words.

You can close the window when it's finished. Uploading a large deployment can take several hours; keep the computer switched on and connected.

---

## See what's already uploaded, and download it

You can list the files stored for any of your deployments (finished ones too) and download them, with the same upload login. No object-store key is needed.

```bash
cehbio uploaded --deployment dep000123 --data-type snapshot_images            # writes dep000123_snapshot_images_files.csv
cehbio uploaded --deployment "Site name" --name-prefix 202605                  # only files whose names start with 202605
cehbio uploaded --deployment dep000123 --download E:/copies                    # also download them (skips ones already there)
```

In R: `cehbio_uploaded_files("dep000123")` returns a table (file name, size, when it was stored), and `cehbio_download_files("dep000123", filenames = c(...), dest = "downloads")` downloads them.

Big deployments take a while to list: the store sends 1,000 files at a time. `--name-prefix` (R: `name_prefix`) lists part of one, e.g. one month.

## Run the analysis yourself on what you've uploaded

You don't need to download a whole deployment first. Add `--from-ukceh` to `cehbio run`, with your deployment ID (or part of its site name):

```bash
cehbio run images --deployment dep000123 --from-ukceh --device ami-trap
cehbio run birds --deployment "Site name" --from-ukceh --project my-site-2026
```

In R: `cehbio_run("images", deployment = "dep000123", from_ukceh = TRUE, device = "ami-trap")`.

It uses your own upload login, so you only ever see your own deployments. The run is split into parts as usual; each part fetches just its own batch of files, runs on them, and deletes its copies. So you don't need room for the whole deployment on your computer. The files on the UKCEH store are only read: nothing there is ever changed or deleted. Results go in your results folder under `--project` (default: the deployment's country, e.g. `costa-rica`), and `cehbio status`, `cehbio report` and the rest work as for any other run.

If you still have the original SD cards or drives, running on those with `--folder` is quicker, since nothing has to be downloaded.

## Good to know

- **Your files are never changed, moved or deleted.** The tool only reads them.
- **Interrupted?** If your computer goes to sleep, loses its connection or you close the window, just run `cehbio upload` again with the same answers. It carries on where it left off.
- **Nothing is uploaded twice.** Before it starts, the tool checks which files are already on the UKCEH data store, for the whole deployment at once (a few minutes for 100,000 files), and skips them.
- **How long it takes:** mostly your internet speed. Every 30 seconds it says how much is done, the speed and about how long is left. A big card (hundreds of GB) on fast broadband takes a few hours; leave the computer on and stop it from going to sleep.
- **What gets uploaded:** for images, `.jpg` files; for sound, `.wav` files. Other files, very small or empty files (under 10 KB) and the recycle bin are ignored. **Zip files are not uploaded**: unzip them first.
- **A record of every upload is kept for you.** Every file is logged in a spreadsheet (`.csv`) in the `ceh-biomonitoring-results\upload_logs` folder inside your user folder, e.g. `C:\Users\you\ceh-biomonitoring-results\upload_logs` (if you first used the tool before November 2026: `C:\Users\you\ceh-biomonitoring\outputs\upload_logs`). If you contact us about an upload, it helps to attach this log.
- **Updating the tool:** occasionally we may ask you to update. Run the installer again (Part 1, step 2), from the newest pack or download.

---

## Problems and questions

**It says the upload service didn't accept my username or password.**
- Logins from before December 2026, including the old shared login, no longer work: each person has their own. If you don't have one, email us for one.
- If it didn't ask for your login, it used one saved on your computer, and it says where: the `UKCEH_username` and `UKCEH_password` lines in your credentials file, or the `CEHBIO_UPLOAD_USER` and `CEHBIO_UPLOAD_PASSWORD` settings. It offers to let you type your own instead. To stop it using the old one, put your own login in its place, or delete those lines.
- Check you've copied the username and password exactly, from the two separate emails we sent.

**Some files failed to upload.**
This is usually a short break in the internet connection or the upload service. The tool already tried them again once. Run `cehbio upload` again with the same answers; only the failed files are tried. **On a slow or patchy connection** (rural broadband, mobile data), send fewer files at once: `cehbio upload --parallel 2` (slower, but steadier; in R, `cehbio_upload(parallel = 2)`). The default is 8. If they still fail a few hours later, email [alyduf@ceh.ac.uk](mailto:alyduf@ceh.ac.uk) and attach the upload log (see [Good to know](#good-to-know)).

**My deployment isn't in the list.**
You only see the deployments given to your login. If it's one UKCEH set up for you, email us and we'll add it to your login (no new login needed; it appears within a minute). If it's new, ask for it with `cehbio deployments request`: see [Setting up your sites](setting-up-sites.md). Once UKCEH has approved your request, it's yours and appears in the list. Never upload it to another deployment: the service refuses deployments that aren't yours.

**It says my login can't upload to a deployment, or the data goes in a different bucket.**
The upload service checks every file: the deployment must be yours and active, and the data goes in that deployment's own bucket. Choose the deployment from the list rather than typing it, and email us if it should be yours.

**I uploaded files to the wrong deployment or data type.**
Email [alyduf@ceh.ac.uk](mailto:alyduf@ceh.ac.uk) as soon as you can, saying what you uploaded and where to. We'll move the files to the right place.

**It says "That folder doesn't exist", or it finds far fewer files than I expect.**
- Check the path is complete. Drag the folder into the window to paste it exactly.
- Your computer's security settings may block access to some places, such as some network drives or OneDrive folders that aren't downloaded. Copy the files to a folder on your computer, e.g. on your Desktop, and upload from there.
- Check you chose the right data type: images look for `.jpg` files, recordings for `.wav` files.

**It finds many more files than I expect.**
You've probably chosen a folder that also contains other deployments' data. Choose the folder for just this deployment.

**It says the username or password is wrong.**
Check them carefully; they are case-sensitive. If they still don't work, email us.

**"cehbio is not recognized" or "command not found".**
Close the window and open a new one: windows opened before the install don't know about `cehbio` yet. If it still isn't found, run the installer again. On Windows, this always works too:

```
& "$env:LOCALAPPDATA\ceh-biomonitoring\env\Scripts\cehbio.exe" upload
```

**`cehbio` is blocked by my computer's security.**
Some organisations block programs they don't recognise. Use this instead, which does exactly the same:

```
& "$env:LOCALAPPDATA\ceh-biomonitoring\env\Scripts\python.exe" -m ceh_biomonitoring upload
```

(on a Mac or Linux: `~/.local/share/ceh-biomonitoring/env/bin/python -m ceh_biomonitoring upload`)

If that is blocked too, ask your IT team, or email us.

**How do I return to the upload tool after closing the window?**
You don't need to set anything up again. Start from [Part 2](#part-2-upload-your-data-every-time).

**How do I remove everything once our survey has finished?**
Delete the folder the installer made: on Windows, `%LOCALAPPDATA%\ceh-biomonitoring` (paste that into File Explorer's address bar), and the file `cehbio.cmd` in `%USERPROFILE%\.local\bin`; on a Mac or Linux, `~/.local/share/ceh-biomonitoring` and `~/.local/bin/cehbio`. Keep the upload logs if you'd like a record of what you sent.

---

## For regular uploaders

You can give all the answers in one command and skip the questions, for example:

```
cehbio upload --name "Your Name" --country "United Kingdom" --deployment "Site name" --data-type snapshot_images --folder E:\ --yes
```

The username and password are still asked for. To avoid typing them each time, on a computer that only you use, either set the environment variables `CEHBIO_UPLOAD_USER` and `CEHBIO_UPLOAD_PASSWORD`, or put them in your credentials file as `UKCEH_username` and `UKCEH_password` (see `credentials/credentials.example.json`). `cehbio upload --help` lists every option.
