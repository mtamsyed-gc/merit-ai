@echo off
rem Merit AI: take the snapshot of the pool's live submissions, build the analysis base tables from it and run gate G2
rem for every cedant. Output: <pool>\base\<snapshot ID> (tables, reports, G2.xlsx).
pushd "%~dp0.."
set /p POOL=Pool folder, full path: 
py run.py snapshot --pool "%POOL%"
if errorlevel 1 goto end
py run.py base --pool "%POOL%"
:end
echo.
echo Exit code %ERRORLEVEL% (0 = passed, 1 = a cedant stopped at G2, 3 = flags to review). Press any key to close.
pause >nul
popd
