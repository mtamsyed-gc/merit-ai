@echo off
rem Merit AI: list the Merit runs found under a folder, for example a network folder that holds several cedants' runs.
rem Read-only: nothing is changed, loaded or written. Each run is shown with its valuation date and contract version.
rem To try one of them, run 03_Check_run.cmd and paste its path.
pushd "%~dp0.."
set /p ROOT=Folder to search, full path (e.g. a network folder that holds Merit runs): 
if not defined ROOT goto none
rem a path pasted with its quotes is taken without them; one ending in a backslash gets a dot, or the backslash
rem would swallow the closing quote
set "ROOT=%ROOT:"=%"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT%."
py run.py runs "%ROOT%"
goto done
:none
echo No folder was typed.
:done
echo.
echo Exit code %ERRORLEVEL% (0 = search finished, 2 = no such folder). Press any key to close.
pause >nul
popd
