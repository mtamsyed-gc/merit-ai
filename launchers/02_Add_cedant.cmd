@echo off
rem Merit AI: register a cedant in the pool's key file and print its pool ID. The first time, it creates the key file.
rem The key file holds the cedant names and the hashing secrets: keep it OUTSIDE this folder and OUTSIDE the pool folder.
pushd "%~dp0.."
set /p KEYS=Key file, full path (e.g. D:\MeritAI_keys\pool_keys.json): 
if not exist "%KEYS%" py run.py keys-init --keys "%KEYS%"
set /p NAME=Cedant name, exactly as Merit's master cedant name: 
py run.py keys-add --keys "%KEYS%" --name "%NAME%"
echo.
echo Exit code %ERRORLEVEL% (0 = done). Press any key to close.
pause >nul
popd
