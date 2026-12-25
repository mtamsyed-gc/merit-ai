@echo off
rem Merit AI: close a review ticket that the monitoring opened, with the name of the person and what was done.
rem The tickets are in <pool>\monitoring\tickets.csv. Nothing closes by itself.
pushd "%~dp0.."
set "POOL="
set "TICKET="
set "WHO="
set "WHAT="
set /p POOL=Pool folder, full path: 
if defined POOL set "POOL=%POOL:"=%"
set /p TICKET=Ticket (e.g. T0001): 
if defined TICKET set "TICKET=%TICKET:"=%"
set /p WHO=Your name (who closes it): 
if defined WHO set "WHO=%WHO:"=%"
set /p WHAT=What was done (one line): 
if defined WHAT set "WHAT=%WHAT:"=%"
py run.py ticket-close "%TICKET%" --pool "%POOL%" --closed-by "%WHO%" --resolution "%WHAT%"
echo.
echo Exit code %ERRORLEVEL% (0 = closed, 2 = not closed). Press any key to close.
pause >nul
popd
