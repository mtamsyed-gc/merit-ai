@echo off
rem Merit AI: run gates G4 and G5 again on a model as it was fitted, after a Flag was signed (launcher 12). Nothing is fitted.
pushd "%~dp0.."
set "POOL="
set /p POOL=Pool folder, full path: 
if defined POOL set "POOL=%POOL:"=%"
set "MODEL="
set /p MODEL=Model (M1 = trend and projection, M2 = relativities): 
set "SIGN="
set /p SIGN=Sign-off file, full path (Enter if there is none): 
if defined SIGN set "SIGN=%SIGN:"=%"
set "SIGNARG="
if defined SIGN set SIGNARG=--signoffs "%SIGN%"
py run.py model-gate "%MODEL%" --pool "%POOL%" %SIGNARG%
echo.
echo Exit code %ERRORLEVEL% (0 = both gates passed, 1 = stopped, 2 = not run, 3 = flags to sign). Press any key to close.
pause >nul
popd
