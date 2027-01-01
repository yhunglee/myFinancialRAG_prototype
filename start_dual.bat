@echo off
setlocal
pushd "%~dp0" || exit /b 1
if /I not "%CONDA_DEFAULT_ENV%"=="py313" call "%USERPROFILE%\anaconda3\Scripts\activate.bat" py313
if /I not "%CONDA_DEFAULT_ENV%"=="py313" exit /b 1
python -X utf8 -u dual_models.py %*
set "RC=%ERRORLEVEL%"
popd
exit /b %RC%
