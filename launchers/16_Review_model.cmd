@echo off
rem Merit AI: the independent reviewer's sign-off of a fitted model (check G5.7). The model is fitted again from the same
rem snapshot and every file must come out identical; then the review is recorded and gates G4 and G5 run again.
rem The reviewer is not the person who fitted the model. Takes as long as the fit.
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
set "WHO="
set /p WHO=Your name (the reviewer): 
if defined WHO set "WHO=%WHO:"=%"
set "SIGN="
set /p SIGN=Sign-off file, full path (Enter if there is none): 
if defined SIGN set "SIGN=%SIGN:"=%"
set "SIGNARG="
if defined SIGN set SIGNARG=--signoffs "%SIGN%"
py run.py model-review "%MODEL%" --pool "%POOL%" --reviewer "%WHO%" %SIGNARG% %SNAPARG%
echo.
echo Exit code %ERRORLEVEL% (0 = both gates passed, 1 = stopped, 2 = not recorded, 3 = flags to sign). Press any key to close.
pause >nul
popd
