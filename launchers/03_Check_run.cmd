@echo off
rem Merit AI: export one finished Merit run to the pool's staging folder, anonymised, and run gate G1 on it.
rem Nothing is loaded into the pool. The gate report is written to <pool>\gate_reports\_check_<pool ID>.
pushd "%~dp0.."
set /p RUN=Merit run outputs folder (the run's 04_Outputs): 
if defined RUN set "RUN=%RUN:"=%"
set /p POOLID=Pool ID of the cedant (e.g. P001): 
set /p KEYS=Key file, full path: 
if defined KEYS set "KEYS=%KEYS:"=%"
set /p POOL=Pool folder, full path: 
if defined POOL set "POOL=%POOL:"=%"
set /p BASIS=Basis file of the run (JSON, see README): 
if defined BASIS set "BASIS=%BASIS:"=%"
py run.py check "%RUN%" --pool-id %POOLID% --keys "%KEYS%" --pool "%POOL%" --basis "%BASIS%"
echo.
echo Exit code %ERRORLEVEL% (0 = passed, 1 = stopped, 3 = flagged). Press any key to close.
pause >nul
popd
