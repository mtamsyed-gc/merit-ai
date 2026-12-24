@echo off
rem Merit AI: record the second actuary's review of a client pack as it stands and run gate G7 again (check G7.5).
rem The reviewer is not the person who prepared the pack. A pack rebuilt after the review is reviewed again.
pushd "%~dp0.."
set "POOL="
set "POOLID="
set "WHO="
set /p POOL=Pool folder, full path: 
if defined POOL set "POOL=%POOL:"=%"
set /p POOLID=Pool ID of the client (e.g. P001): 
set /p WHO=Your name (the reviewer): 
if defined WHO set "WHO=%WHO:"=%"
py run.py review --pool "%POOL%" --pool-id "%POOLID%" --reviewer "%WHO%"
echo.
echo Exit code %ERRORLEVEL% (0 = released, 1 = not released: see the checks above, 2 = not recorded). Press any key to close.
pause >nul
popd
