@echo off
rem Merit AI: the models on made-up data with planted effects. Writes a demonstration pool to out\model_demo_pool, fits M1, M2 and M3,
rem and M4 (reserve ranges) on a second, smaller pool with planted reporting delays (out\model_demo_pool_reserves);
rem signs every Flag as a made-up person, reviews each (each is fitted twice). About a quarter of an hour. Nothing leaves this computer.
pushd "%~dp0.."
py run.py model-demo
echo.
echo Exit code %ERRORLEVEL% (0 = passed, 1 = failed). Press any key to close.
pause >nul
popd
