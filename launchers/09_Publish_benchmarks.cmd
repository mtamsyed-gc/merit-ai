@echo off
rem Merit AI: enter the benchmarks of the pool's latest snapshot in the register of published versions.
rem Only a version that passed gate G3, every Flag signed, can be published. A client pack reads a published version.
rem Once a version is published, another snapshot is published only after its publication window (launcher 24) said
rem "new version", and under that quarter's label: the label typed here is then not used.
pushd "%~dp0.."
set "POOL="
set "LABEL="
set /p POOL=Pool folder, full path: 
if defined POOL set "POOL=%POOL:"=%"
set /p LABEL=Label of this version, for example 2026Q2: 
if defined LABEL set "LABEL=%LABEL:"=%"
py run.py publish --pool "%POOL%" --label "%LABEL%"
echo.
echo Exit code %ERRORLEVEL% (0 = published, 2 = not published: see the line above). Press any key to close.
pause >nul
popd
