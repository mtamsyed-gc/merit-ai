@echo off
rem Merit AI: export one finished Merit run, run gate G1 and, if it passes, load the submission into the pool.
rem Every attempt is written to <pool>\register\ingest_register.csv, accepted or rejected, with the reasons.
pushd "%~dp0.."
set /p RUN=Merit run outputs folder (the run's 04_Outputs): 
set /p POOLID=Pool ID of the cedant (e.g. P001): 
set /p KEYS=Key file, full path: 
set /p POOL=Pool folder, full path: 
set /p BASIS=Basis file of the run (JSON, see README): 
set /p WHO=Your name (the approver written to the ingest register): 
echo Gate G1 is not complete until check G1.3 (match rate) is built.
set /p DEV=Type YES to load a run that passes the built checks, labelled "PASS (incomplete)": 
set FLAG=
if /i "%DEV%"=="YES" set FLAG=--allow-incomplete
py run.py ingest "%RUN%" --pool-id %POOLID% --keys "%KEYS%" --pool "%POOL%" --basis "%BASIS%" --approved-by "%WHO%" %FLAG%
echo.
echo Exit code %ERRORLEVEL% (0 = loaded, 1 = not loaded: see the lines above). Press any key to close.
pause >nul
popd
