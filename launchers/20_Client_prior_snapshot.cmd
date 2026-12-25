@echo off
rem Merit AI: the pool without one client. Takes a snapshot that leaves the client out and builds its base tables (gate G2).
rem A client's prediction is made from models fitted on this snapshot, so that its own data is not counted twice.
rem Next: launchers 14 to 17 for M1, M2 and M3, giving the snapshot ID this step prints; then launcher 21.
pushd "%~dp0.."
set "POOL="
set "POOLID="
set /p POOL=Pool folder, full path: 
if defined POOL set "POOL=%POOL:"=%"
set /p POOLID=Pool ID of the client to leave out (e.g. P001): 
if defined POOLID set "POOLID=%POOLID:"=%"
set "SIGN="
set /p SIGN=Sign-off file, full path (Enter if there is none): 
if defined SIGN set "SIGN=%SIGN:"=%"
set "SIGNARG="
if defined SIGN set SIGNARG=--signoffs "%SIGN%"
py run.py client-prior "%POOLID%" --pool "%POOL%" %SIGNARG%
echo.
echo Exit code %ERRORLEVEL% (0 = base tables built and G2 passed, 1 = stopped, 2 = not taken, 3 = flags to sign). Press any key to close.
pause >nul
popd
