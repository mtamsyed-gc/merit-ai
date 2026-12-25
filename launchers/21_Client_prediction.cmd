@echo off
rem Merit AI: one client's prediction from released models, with gate G6. Reads only: no model is fitted or changed.
rem Needs the prior snapshot (the pool without the client, launcher 20) with M1, M2 and M3 released on it.
rem With M5 released there too, the cost above the large-claim cap is added as the large-loss load.
rem Output: <pool>\client\<snapshot ID>\<pool ID>\prediction\<scenario> (prediction.md, tables, G6.xlsx) and a line in scenario_log.csv.
rem Without a released M5 the cost above the large-claim cap is not in the result, and the result says so.
pushd "%~dp0.."
set "POOL="
set "POOLID="
set "PRIOR="
set "WHO="
set "SCEN="
set "TARGET="
set "RATE="
set "TREND="
set "SIGN="
set /p POOL=Pool folder, full path: 
if defined POOL set "POOL=%POOL:"=%"
set /p POOLID=Pool ID of the client (e.g. P001): 
if defined POOLID set "POOLID=%POOLID:"=%"
set /p PRIOR=Prior snapshot ID (the pool without the client, from launcher 20): 
if defined PRIOR set "PRIOR=%PRIOR:"=%"
set /p WHO=Your name (who prepares the prediction): 
if defined WHO set "WHO=%WHO:"=%"
set /p SCEN=Scenario name, letters and digits (Enter for base; a typed start month, rate change or trend needs a name): 
if defined SCEN set "SCEN=%SCEN:"=%"
set /p TARGET=First month of the 12-month target period, YYYY-MM (Enter for the 12 months after the client's latest developed month): 
if defined TARGET set "TARGET=%TARGET:"=%"
set /p RATE=Rate change against the expiring rate, as a fraction such as 0.05 (Enter for none): 
if defined RATE set "RATE=%RATE:"=%"
set /p TREND=Annual trend to use in place of model M1's, as a fraction such as 0.08 (Enter to use M1): 
if defined TREND set "TREND=%TREND:"=%"
set /p SIGN=Sign-off file, full path (Enter if there is none): 
if defined SIGN set "SIGN=%SIGN:"=%"
set "ARGS="
if defined SCEN set ARGS=%ARGS% --scenario "%SCEN%"
if defined TARGET set ARGS=%ARGS% --target "%TARGET%"
if defined RATE set ARGS=%ARGS% --rate-change %RATE%
if defined TREND set ARGS=%ARGS% --trend %TREND%
if defined SIGN set ARGS=%ARGS% --signoffs "%SIGN%"
py run.py client-predict "%POOLID%" --pool "%POOL%" --prior-snapshot "%PRIOR%" --prepared-by "%WHO%" %ARGS%
echo.
echo Exit code %ERRORLEVEL% (0 = gate G6 passed, 1 = stopped, 2 = not predicted, 3 = flags to sign). Press any key to close.
pause >nul
popd
