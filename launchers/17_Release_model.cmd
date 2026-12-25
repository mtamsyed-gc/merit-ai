@echo off
rem Merit AI: release a model version. Needs: its spec signed by the owner, gates G4 and G5 passed with every Flag signed,
rem the files as the reviewer signed them. A released version is frozen.
pushd "%~dp0.."
set "POOL="
set /p POOL=Pool folder, full path: 
if defined POOL set "POOL=%POOL:"=%"
set "MODEL="
set "SNAP="
set "SNAPARG="
set /p MODEL=Model (M1 = trend and projection, M2 = relativities, M3 = expected loss ratio by policyholder, M4 = reserve ranges, M5 = large claims): 
if defined MODEL set "MODEL=%MODEL:"=%"
set /p SNAP=Snapshot ID (Enter for the latest snapshot of the whole pool): 
if defined SNAP set "SNAP=%SNAP:"=%"
if defined SNAP set SNAPARG=--snapshot "%SNAP%"
set "SIGN="
set /p SIGN=Sign-off file, full path (Enter if there is none): 
if defined SIGN set "SIGN=%SIGN:"=%"
set "SIGNARG="
if defined SIGN set SIGNARG=--signoffs "%SIGN%"
py run.py model-release "%MODEL%" --pool "%POOL%" %SIGNARG% %SNAPARG%
echo.
echo Exit code %ERRORLEVEL% (0 = released, 2 = not released: the reason is above). Press any key to close.
pause >nul
popd
