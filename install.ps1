# Install (or update) the toolkit on Windows. Nothing to install first: no Miniforge or conda, no admin
# rights. Double-click install-windows.bat, or in PowerShell:
#
#   powershell -ExecutionPolicy Bypass -File install.ps1 bats          (or: birds, images, "birds bats", all)
#
# It gets uv (a small program that fetches Python and packages), which gets Python 3.14, and puts
# everything in %LOCALAPPDATA%\ceh-biomonitoring (or $env:CEHBIO_HOME). The `cehbio` command then works in
# any new terminal. R users can do the same from R with cehbio::cehbio_install(): it uses the same folder.
#
# In the UKCEH partner upload pack, the upload tool (a .whl file) sits beside this script: then only the
# upload tool is installed, from that file.
param([Parameter(ValueFromRemainingArguments = $true)] [string[]] $Pipelines)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$Known = "birds", "bats", "images", "validation", "reports", "videos", "all"
# the installer's menu numbers, and everyday names, mean these
$Names = @{ "1" = "birds"; "2" = "bats"; "3" = "images"; "4" = "validation"; "5" = "videos"; "6" = "all";
            "bird" = "birds"; "bat" = "bats"; "moths" = "images"; "moth" = "images"; "insects" = "images";
            "photos" = "images"; "expert" = "validation"; "checks" = "validation"; "video" = "videos"; "everything" = "all" }
$Pipelines = @($Pipelines | ForEach-Object { $_ -split "[ ,]+" } | Where-Object { $_ } |
               ForEach-Object { $k = $_.ToLower(); if ($Names.ContainsKey($k)) { $Names[$k] } else { $k } })
foreach ($p in $Pipelines) {
    if ($Known -notcontains $p) { throw "Unknown choice '$p'. Use the menu's numbers (1-6), or: $($Known -join ', ')" }
}
$Extras = (@("reports") + $Pipelines | Select-Object -Unique) -join ","

$Home_ = if ($env:CEHBIO_HOME) { $env:CEHBIO_HOME } else { Join-Path $env:LOCALAPPDATA "ceh-biomonitoring" }
New-Item -ItemType Directory -Force (Join-Path $Home_ "uv") | Out-Null
$env:UV_PYTHON_INSTALL_DIR = Join-Path $Home_ "python"
$env:UV_NO_MODIFY_PATH = "1"
$env:UV_PYTHON_PREFERENCE = "only-managed"
$env:UV_LINK_MODE = "copy"
if (-not $env:UV_CACHE_DIR) { $env:UV_CACHE_DIR = Join-Path $Home_ "uv-cache" }   # downloads stay in the toolkit's folder
$env:UV_NATIVE_TLS = "1"                       # Windows' own certificates: works behind organisation networks

$Uv = Join-Path $Home_ "uv\uv.exe"
if (-not (Test-Path $Uv)) {
    $found = Get-Command uv -ErrorAction SilentlyContinue
    if ($found) { $Uv = $found.Source }
    else {
        Write-Host "Getting uv (once) ..."
        $arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "aarch64" } else { "x86_64" }
        $zip = Join-Path $env:TEMP "cehbio-uv.zip"
        $un = Join-Path $env:TEMP ("cehbio-uv-" + [guid]::NewGuid())
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest "https://github.com/astral-sh/uv/releases/latest/download/uv-$arch-pc-windows-msvc.zip" -OutFile $zip -UseBasicParsing
        Expand-Archive $zip $un -Force
        Copy-Item (Get-ChildItem $un -Recurse -Filter uv.exe | Select-Object -First 1).FullName $Uv
        Remove-Item $zip, $un -Recurse -Force
    }
}
& $Uv --version | Out-Null
if ($LASTEXITCODE -ne 0) { throw "This computer won't run uv ($Uv). If programs in your user folder are blocked, ask IT to allow it." }

$PythonVersion = "3.14"                   # the Python the toolkit runs on (one place: change it here)
$Env_ = Join-Path $Home_ "env"
$Py = Join-Path $Env_ "Scripts\python.exe"
$Old = $null
# An environment on an older Python is rebuilt once, with the same pipelines (the models are kept: they
# are in your user folder's .cache). The old one is set aside until the new one works.
if (Test-Path $Py) {
    & $Py -c "import sys; sys.exit(sys.version_info < tuple(map(int, '$PythonVersion'.split('.'))))"
    if ($LASTEXITCODE -ne 0) {
        $Had = & $Py -c "import importlib.util as u; print(','.join(n for n, m in [('birds','tensorflow'),('bats','batdetect2'),('images','flat_bug'),('validation','sklearn'),('videos','av')] if u.find_spec(m)))"
        $Shown = if ($Had) { $Had } else { "core only" }
        Write-Host "Your toolkit runs on an older Python: rebuilding it on Python $PythonVersion, with the pipelines you have ($Shown)."
        if ($Had) { $Extras = ((@($Extras -split ",") + @($Had -split ",")) | Select-Object -Unique) -join "," }
        $Old = Join-Path $Home_ "env-old"
        if (Test-Path $Old) { Remove-Item $Old -Recurse -Force }
        try { Move-Item $Env_ $Old }
        catch { throw "Couldn't set the old environment aside ($Env_): close any program using cehbio (R, terminals, VS Code), then run this again." }
    }
}
if (-not (Test-Path $Py)) {
    Write-Host "Making the toolkit's Python environment (once) ..."
    & $Uv venv --seed --python $PythonVersion $Env_
    if ($LASTEXITCODE -ne 0) { throw "The Python environment wasn't made: see the messages above." }
}

# the partner pack's upload tool, else this folder if it's a copy of the repository, else the newest on GitHub
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Wheel = Get-ChildItem $Here -Filter "ceh_biomonitoring-*.whl" -ErrorAction SilentlyContinue | Sort-Object Name | Select-Object -Last 1
$UploadOnly = [bool]$Wheel
$Source = @("ceh-biomonitoring[$Extras] @ https://github.com/NERC-CEH/ceh-biomonitoring/archive/refs/heads/main.zip")
if ($UploadOnly) { $Source = @($Wheel.FullName) }
elseif ($Here -and (Test-Path (Join-Path $Here "pyproject.toml"))) { $Source = @("$Here[$Extras]") }      # a copy, so the downloaded folder can be deleted afterwards
if ($UploadOnly) { Write-Host "Installing the upload tool ..." }
else { Write-Host "Installing: $Extras (the first time takes a while: the models' packages are large)" }
& $Uv pip install --python $Py --upgrade @Source
if ($LASTEXITCODE -ne 0) { throw "The install didn't finish: see the messages above, then run it again." }
if (-not $UploadOnly) {
    & $Py -m ceh_biomonitoring.reporting.getquarto | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Host "(Quarto, for Word and PDF reports, will be fetched when first needed)" }
}

# the `cehbio` command, in your own PATH (no admin rights needed)
if (-not $env:CEHBIO_NO_COMMAND) {
    $Bin = Join-Path $env:USERPROFILE ".local\bin"
    New-Item -ItemType Directory -Force $Bin | Out-Null
    Set-Content -Path (Join-Path $Bin "cehbio.cmd") -Encoding ascii -Value "@echo off`r`n`"$Py`" -m ceh_biomonitoring %*"
    $UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (-not $UserPath) { $UserPath = "" }
    if (($UserPath -split ";") -notcontains $Bin) {
        [Environment]::SetEnvironmentVariable("Path", ($UserPath.TrimEnd(";") + ";" + $Bin).TrimStart(";"), "User")
    }
}

if ($Old) { Remove-Item $Old -Recurse -Force -ErrorAction SilentlyContinue }   # the new environment works: the old one can go
# the downloads aren't needed once installed: empty uv's cache (several GB)
try { & $Uv cache clean --quiet | Out-Null } catch { }
Write-Host ""
if ($UploadOnly) {
    Write-Host "Done. The upload tool is installed."
    Write-Host "To upload: open Windows PowerShell from the Start menu (a NEW window) and type:  cehbio upload"
} else {
    & $Py -m ceh_biomonitoring.cli pipelines
    Write-Host "Done. Open a NEW terminal (e.g. Windows PowerShell) and try:  cehbio check"
}
