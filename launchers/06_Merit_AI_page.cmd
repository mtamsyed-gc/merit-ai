@echo off
rem Merit AI: the page. Shows a pool folder in the browser: submissions, snapshot, base tables, gates, rules, help.
rem Runs on this computer only (http://127.0.0.1:8768/). Keep this window open while you use the page.
pushd "%~dp0.."
set "POOL="
set /p "POOL=Pool folder, full path (press Enter for the demonstration pool): "
if defined POOL set "POOL=%POOL:"=%"
if defined POOL (
  py run.py page --pool "%POOL%"
) else (
  py run.py page
)
echo.
echo The page has stopped (exit code %ERRORLEVEL%). Press any key to close.
pause >nul
popd
