@echo off
setlocal
pushd "%~dp0" || exit /b 1
if /I "%CONDA_DEFAULT_ENV%"=="py313" goto ready
if defined CONDA_PREFIX if exist "%CONDA_PREFIX%\python.exe" for %%P in ("%CONDA_PREFIX%") do if /I "%%~nxP"=="py313" goto ready
for %%D in ("%USERPROFILE%\anaconda3" "%USERPROFILE%\miniconda3" "%ProgramData%\anaconda3" "%ProgramData%\miniconda3") do (
  if exist "%%~D\Scripts\activate.bat" if exist "%%~D\envs\py313\python.exe" (
    call "%%~D\Scripts\activate.bat" py313
    if errorlevel 1 goto failed
    goto ready
  )
)
call conda activate py313
if errorlevel 1 goto failed
:ready
python -X utf8 chat_history.py --ensure
if errorlevel 1 goto failed
set "EXTRA="
if /I "%~1"=="--headless" set "EXTRA=--headless"
python -X utf8 -m chainlit run app.py -w --host 127.0.0.1 %EXTRA%
if errorlevel 1 goto failed
popd
exit /b 0
:failed
echo Startup stopped. Check the message above and README.md.
popd
pause
exit /b 1
