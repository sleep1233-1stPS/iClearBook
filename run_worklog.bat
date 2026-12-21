@echo off
rem iClearBook worklog server (for the server PC with the shared folder)
setlocal
cd /d "%~dp0"
title iClearBook Worklog Server

rem ===== 1. Find Python (py launcher first, then python) =====
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY python --version >nul 2>&1 && set "PY=python"
if not defined PY goto nopython

rem ===== 2. Create virtual environment (first run only) =====
if exist ".venv\Scripts\python.exe" goto install
echo [1/3] First run: creating program environment...
if exist ".venv" rmdir /s /q ".venv"
%PY% -m venv .venv
if errorlevel 1 goto venvfail

:install
rem ===== 3. Install / update packages (skipped when requirements.txt is unchanged) =====
if exist ".venv\req_ok.txt" fc /b requirements.txt ".venv\req_ok.txt" >nul 2>&1 && goto start
echo [2/3] Checking packages... (first time takes 1-2 minutes)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto pipfail
copy /y requirements.txt ".venv\req_ok.txt" >nul

:start

rem ===== 4. Start =====
rem Start hidden (no black window). This window closes by itself once the program is up.
echo [3/3] Starting... this window closes by itself when ready.
".venv\Scripts\python.exe" run.py --launch --worklog
if errorlevel 2 goto console
if errorlevel 1 goto runfail
goto quit

:console
echo Starting iClearBook WORKLOG SERVER. Staff PCs can use the worklog while this window is open.
".venv\Scripts\python.exe" run.py --worklog
if errorlevel 1 goto runfail
goto quit

:nopython
echo.
echo [ERROR] Python not found.
echo   1) Install Python from https://www.python.org/downloads/
echo      Windows 7: Python 3.8.10 (last version for Windows 7)   Windows 10/11: Python 3.11+
echo   2) On the first install screen, CHECK "Add python.exe to PATH".
echo   3) Close this window and run run_worklog.bat again.
goto end

:venvfail
echo.
echo [ERROR] Could not create .venv. Please send a screenshot of this window.
goto end

:pipfail
echo.
echo [ERROR] Package install failed. Check internet and send a screenshot of this window.
goto end

:runfail
echo.
echo [ERROR] The program stopped with an error. Please send a screenshot of this window.
goto end

:end
echo.
pause
:quit
endlocal
