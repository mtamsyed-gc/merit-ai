@echo off
rem Merit AI: monitoring of the released models on the pool's latest snapshot (Stream 5 step 7). Reads only: no model is fitted or changed.
rem Needs M1, M2 and M3 released on an earlier snapshot of the whole pool (the champion) and the base tables of the latest snapshot.
rem Output: <pool>\monitoring\<snapshot ID> (monitoring.md, tables) and lines in monitoring\log.csv, tickets.csv, champion_challenger_log.csv.
pushd "%~dp0.."
set "POOL="
set "WHO="
set "ASOF="
set "SNAP="
set /p POOL=Pool folder, full path: 
if defined POOL set "POOL=%POOL:"=%"
set /p WHO=Your name (who runs the monitoring): 
if defined WHO set "WHO=%WHO:"=%"
set /p ASOF=As-of date, YYYY-MM-DD (Enter for today): 
if defined ASOF set "ASOF=%ASOF:"=%"
set /p SNAP=Snapshot ID (Enter for the latest snapshot of the whole pool): 
if defined SNAP set "SNAP=%SNAP:"=%"
set "ARGS="
if defined ASOF set ARGS=%ARGS% --as-of "%ASOF%"
if defined SNAP set ARGS=%ARGS% --snapshot "%SNAP%"
py run.py monitor --pool "%POOL%" --run-by "%WHO%" %ARGS%
echo.
echo Exit code %ERRORLEVEL% (0 = no trigger fired among the readings that could be judged, 2 = not monitored, 3 = a trigger fired and a review ticket is open). Press any key to close.
pause >nul
popd
