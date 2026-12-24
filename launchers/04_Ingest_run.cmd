@echo off
rem Merit AI: export one finished Merit run, run gate G1 and, if it passes, load the submission into the pool.
rem Every attempt is written to <pool>\register\ingest_register.csv, accepted or rejected, with the reasons.
rem A run with 85 to 95 percent of its claims linked to a member is loaded as "restricted": level benchmarks only (check G1.3).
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
set /p WHO=Your name (the approver written to the ingest register): 
py run.py ingest "%RUN%" --pool-id %POOLID% --keys "%KEYS%" --pool "%POOL%" --basis "%BASIS%" --approved-by "%WHO%"
echo.
echo Exit code %ERRORLEVEL% (0 = loaded, 1 = not loaded: see the lines above). Press any key to close.
pause >nul
popd
