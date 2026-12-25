@echo off
rem Merit AI: position one cedant against the published benchmarks, write its client pack (a workbook) and run gate G7.
rem A prediction of the client (launcher 21) is carried as its own sheet when its scenario is named: gate G6 is then run again.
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
set "SCEN="
set /p SCEN=Scenario of a prediction to carry in the pack, such as base (Enter for none): 
if defined SCEN set "SCEN=%SCEN:"=%"
set "SIGN="
if defined SCEN set /p SIGN=Sign-off file of the prediction, full path (Enter if there is none): 
if defined SIGN set "SIGN=%SIGN:"=%"
set "CLIENTARG="
if defined CLIENT set CLIENTARG=--client-name "%CLIENT%"
if defined SCEN set CLIENTARG=%CLIENTARG% --scenario "%SCEN%"
if defined SIGN set CLIENTARG=%CLIENTARG% --signoffs "%SIGN%"
py run.py pack --pool "%POOL%" --pool-id "%POOLID%" --prepared-by "%WHO%" %CLIENTARG%
echo.
echo Exit code %ERRORLEVEL% (0 = released, 1 = not released: see the checks above, 2 = not built). Press any key to close.
pause >nul
popd
