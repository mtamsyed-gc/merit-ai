@echo off
rem Merit AI: position one cedant against the published benchmarks, write its client pack (a workbook) and run gate G7.
rem Output: <pool>\client\<snapshot ID>\<pool ID>\pack. The pack is released only after a second actuary reviews it (launcher 11).
pushd "%~dp0.."
set "POOL="
set "POOLID="
set "WHO="
set "CLIENT="
set /p POOL=Pool folder, full path: 
if defined POOL set "POOL=%POOL:"=%"
set /p POOLID=Pool ID of the client (e.g. P001): 
if defined POOLID set "POOLID=%POOLID:"=%"
set /p WHO=Your name (who prepared the pack): 
if defined WHO set "WHO=%WHO:"=%"
set /p CLIENT=Client name for the cover (Enter to show the pool ID only): 
if defined CLIENT set "CLIENT=%CLIENT:"=%"
set "CLIENTARG="
if defined CLIENT set CLIENTARG=--client-name "%CLIENT%"
py run.py pack --pool "%POOL%" --pool-id "%POOLID%" --prepared-by "%WHO%" %CLIENTARG%
echo.
echo Exit code %ERRORLEVEL% (0 = released, 1 = not released: see the checks above, 2 = not built). Press any key to close.
pause >nul
popd
