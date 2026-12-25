@echo off
rem Merit AI: mark a model version withdrawn in the inventory, with the reason. Its files are kept under models\<snapshot>\withdrawn.
rem After that the model can be fitted again on the same snapshot.
pushd "%~dp0.."
set "POOL="
set /p POOL=Pool folder, full path: 
if defined POOL set "POOL=%POOL:"=%"
set "MODEL="
set /p MODEL=Model (M1 = trend and projection, M2 = relativities, M3 = expected loss ratio by policyholder, M4 = reserve ranges, M5 = large claims): 
set "SNAP="
set "WHY="
set /p SNAP=Snapshot ID (from models\inventory.csv): 
set /p WHY=Reason: 
if defined WHY set "WHY=%WHY:"=%"
py run.py model-withdraw "%MODEL%" --pool "%POOL%" --snapshot "%SNAP%" --reason "%WHY%"
echo.
echo Exit code %ERRORLEVEL% (0 = withdrawn, 2 = not withdrawn). Press any key to close.
pause >nul
popd
