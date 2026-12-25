@echo off
rem Merit AI: fit model M1 (trend and projection), M2 (relativities), M3 (expected loss ratio by policyholder; M1 and M2
rem must be fitted on the snapshot first), M4 (reserve ranges) or M5 (large claims: the tail above a threshold and how
rem often a claimant passes it) on the pool's latest snapshot and run gates G4 and G5.
rem Output: <pool>\models\<snapshot ID>\<model> (tables, model_card.md, G4.xlsx, G5.xlsx) and a row in models\inventory.csv.
rem The base tables must have passed gate G2 for every cedant. M2 with its bootstrap takes minutes.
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
set "OWNER="
set "RISK="
set "NEXT="
set /p WHO=Your name (the person fitting the model): 
if defined WHO set "WHO=%WHO:"=%"
set /p OWNER=Model owner: 
if defined OWNER set "OWNER=%OWNER:"=%"
set /p RISK=Risk rating (High, Medium or Low): 
if defined RISK set "RISK=%RISK:"=%"
set /p NEXT=Next review date (YYYY-MM-DD): 
if defined NEXT set "NEXT=%NEXT:"=%"
set "SIGN="
set /p SIGN=Sign-off file, full path (Enter if there is none): 
if defined SIGN set "SIGN=%SIGN:"=%"
set "SIGNARG="
if defined SIGN set SIGNARG=--signoffs "%SIGN%"
py run.py model "%MODEL%" --pool "%POOL%" --fitted-by "%WHO%" --owner "%OWNER%" --risk-rating "%RISK%" --next-review "%NEXT%" %SIGNARG% %SNAPARG%
echo.
echo Exit code %ERRORLEVEL% (0 = both gates passed, 1 = stopped, 2 = not fitted, 3 = flags to sign). Press any key to close.
pause >nul
popd
