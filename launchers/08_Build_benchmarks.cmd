@echo off
rem Merit AI: build the benchmark tables of the pool's latest snapshot from its base tables and run gate G3.
rem Output: <pool>\bench\<snapshot ID> (cube, benchmarks, trend, development, provider index, G3.xlsx).
rem The base tables must have passed gate G2 for every cedant: a Flag there is signed first (launcher 12).
pushd "%~dp0.."
set "POOL="
set "SIGN="
set /p POOL=Pool folder, full path: 
if defined POOL set "POOL=%POOL:"=%"
set /p SIGN=Sign-off file, full path (Enter if there is none): 
if defined SIGN set "SIGN=%SIGN:"=%"
set "SIGNARG="
if defined SIGN set SIGNARG=--signoffs "%SIGN%"
py run.py bench --pool "%POOL%" %SIGNARG%
echo.
echo Exit code %ERRORLEVEL% (0 = passed, 1 = stopped at G3, 2 = not built, 3 = flags to sign). Press any key to close.
pause >nul
popd
