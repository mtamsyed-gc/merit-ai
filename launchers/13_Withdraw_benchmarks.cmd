@echo off
rem Merit AI: withdraw a published benchmark version, for example after a rule changed or a fault was found.
rem The version is kept under <pool>\bench\withdrawn and stays in the register, marked withdrawn with the reason.
rem After that the snapshot can be built (08) and published (09) again. Packs built on the withdrawn version are built again.
pushd "%~dp0.."
set "POOL="
set "SNAP="
set "WHY="
set /p POOL=Pool folder, full path: 
if defined POOL set "POOL=%POOL:"=%"
set /p SNAP=Snapshot ID of the published version (as in bench\register.csv): 
if defined SNAP set "SNAP=%SNAP:"=%"
set /p WHY=Reason, in a few words: 
if defined WHY set "WHY=%WHY:"=%"
py run.py withdraw --pool "%POOL%" --snapshot "%SNAP%" --reason "%WHY%"
echo.
echo Exit code %ERRORLEVEL% (0 = withdrawn, 2 = not withdrawn: see the line above). Press any key to close.
pause >nul
popd
