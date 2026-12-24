@echo off
rem Merit AI: the models on made-up data with planted effects. Writes a demonstration pool to out\model_demo_pool, fits M1 and M2,
rem signs every Flag as a made-up person, reviews both (each is fitted twice). About ten minutes. Nothing leaves this computer.
pushd "%~dp0.."
py run.py model-demo
echo.
echo Exit code %ERRORLEVEL% (0 = passed, 1 = failed). Press any key to close.
pause >nul
popd
