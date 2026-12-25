@echo off
rem Merit AI: the quarterly publication window (D-10). Says whether the quarter gets a new benchmark version or
rem carries the published one forward, and records it in <pool>\register\publication_windows.csv. Publishes nothing:
rem a new version is built and published with launchers 08 and 09, behind gate G3.
pushd "%~dp0.."
set "POOL="
set "WHO="
set "ASOF="
set /p POOL=Pool folder, full path: 
if defined POOL set "POOL=%POOL:"=%"
set /p WHO=Your name (who records the decision): 
if defined WHO set "WHO=%WHO:"=%"
set /p ASOF=As-of date, YYYY-MM-DD (Enter for today): 
if defined ASOF set "ASOF=%ASOF:"=%"
set "ARGS="
if defined ASOF set ARGS=%ARGS% --as-of "%ASOF%"
py run.py window --pool "%POOL%" --decided-by "%WHO%" %ARGS%
echo.
echo Exit code %ERRORLEVEL% (0 = recorded, 2 = not recorded). Press any key to close.
pause >nul
popd
