@echo off
rem Double-click to install the UKCEH biomonitoring toolkit on Windows. Nothing else to install first.
echo.
echo UKCEH biomonitoring toolkit: install or update
echo.
set PIPES=
rem In the partner upload pack (the upload tool's .whl file is here) there's nothing to choose.
if exist "%~dp0ceh_biomonitoring-*.whl" goto run
echo What do you want to install? Type the numbers, e.g.  1 3  (or just press Enter for uploading and reports only)
echo.
echo    1  Birds     (audible recordings: BirdNET and Perch)
echo    2  Bats      (ultrasonic recordings: BatDetect2)
echo    3  Moths     (light-trap photos: insects, moths and species)
echo    4  Expert checks  (clips and Mothbot packages for experts)
echo    5  Videos    (a night at the light trap, soundscapes)
echo    6  Everything
echo.
set /p PIPES="> "
:run
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %PIPES%
echo.
pause
