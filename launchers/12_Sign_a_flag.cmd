@echo off
rem Merit AI: record a sign-off for one Flag of a gate report. The step that raised the Flag prints what to type:
rem the check, the subject and the fingerprint. The role is the gate's signer (G1, G2: Pool owner; G3: Lead actuary).
rem Run the step again with the sign-off file to see the Flag as signed.
pushd "%~dp0.."
set "SIGN="
set "CHECK="
set "SUBJECT="
set "FP="
set "WHO="
set "ROLE="
set "WHY="
set /p SIGN=Sign-off file, full path (it is created if it does not exist): 
if defined SIGN set "SIGN=%SIGN:"=%"
set /p CHECK=Check, for example G2.6: 
if defined CHECK set "CHECK=%CHECK:"=%"
set /p SUBJECT=Subject, as printed (a pool ID or a snapshot ID): 
if defined SUBJECT set "SUBJECT=%SUBJECT:"=%"
set /p FP=Fingerprint, as printed: 
if defined FP set "FP=%FP:"=%"
set /p WHO=Your name: 
if defined WHO set "WHO=%WHO:"=%"
set /p ROLE=Your role for this gate (Pool owner or Lead actuary): 
if defined ROLE set "ROLE=%ROLE:"=%"
set /p WHY=Reason, in a few words: 
if defined WHY set "WHY=%WHY:"=%"
py run.py signoff "%CHECK%" "%SUBJECT%" "%FP%" "%WHO%" "%ROLE%" "%WHY%" --signoffs "%SIGN%"
echo.
echo Exit code %ERRORLEVEL% (0 = recorded). Press any key to close.
pause >nul
popd
