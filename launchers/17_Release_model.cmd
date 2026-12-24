@echo off
rem Merit AI: release a model version. Needs: its spec signed by the owner, gates G4 and G5 passed with every Flag signed,
rem the files as the reviewer signed them. A released version is frozen.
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
py run.py model-release "%MODEL%" --pool "%POOL%" %SIGNARG%
echo.
echo Exit code %ERRORLEVEL% (0 = released, 2 = not released: the reason is above). Press any key to close.
pause >nul
popd
