@echo off
REM =====================================================
REM  OPCG-海贼王卡牌库 - One-click Launcher (Windows)
REM
REM  This file is GENERATED from _shared\launchers\_start.bat.template.
REM  DO NOT EDIT — edit the template instead and re-run:
REM     powershell -ExecutionPolicy Bypass -File ..\_shared\launchers\_sync.ps1 -Target "%~dp0"
REM
REM  Behavior:
REM    1. Verify Node.js + pick pnpm or npm
REM    2. Install deps on first run
REM    3. If port already in use: just open the browser (another instance running)
REM    4. Otherwise: kill any stale listener, then spawn `next dev` in a SEPARATE
REM       labeled window so the user can tell launcher from server at a glance
REM    5. In the LAUNCHER window: poll the port with netstat until ready,
REM       then open the browser and exit. Server keeps running in its own window.
REM
REM  Press Ctrl+C in the "OPCG Server" window to stop the dev server.
REM  The launcher window auto-closes after the browser opens.
REM =====================================================

chcp 65001 >nul
setlocal EnableDelayedExpansion

set FRONTEND_PORT=8130
set FRONTEND_URL=http://localhost:8130/
set WINDOW_TITLE=OPCG Server
set PROJECT_NAME=OPCG-海贼王卡牌库

cd /d "%~dp0"

echo.
echo ============================================
echo  %PROJECT_NAME% - One-click Launcher
echo  Frontend: %FRONTEND_URL%
echo ============================================
echo.

REM 1) Node.js
where node >nul 2>&1
if errorlevel 1 (
  echo [ERROR] Node.js not found. Install from https://nodejs.org/
  pause
  exit /b 1
)
for /f "delims=" %%v in ('node -v') do set NODE_VER=%%v
echo [OK] Node.js %NODE_VER%

REM 2) Package manager
set PM=
set PM_CMD=
where pnpm >nul 2>&1
if not errorlevel 1 (
  set PM=pnpm
  set PM_CMD=pnpm
) else (
  where npm >nul 2>&1
  if not errorlevel 1 (
    set PM=npm
    set PM_CMD=npm
  ) else (
    echo [ERROR] Neither pnpm nor npm found.
    pause
    exit /b 1
  )
)
echo [OK] Package manager: %PM%

REM 3) Install deps if missing
if not exist "node_modules\next\package.json" (
  echo [*] First run, installing dependencies...
  call %PM_CMD% install
  if errorlevel 1 (
    echo [ERROR] Dependency installation failed.
    pause
    exit /b 1
  )
) else (
  echo [OK] Dependencies ready
)

REM 4) If port is already in use, just open the browser (assume another instance is running)
netstat -ano | findstr ":%FRONTEND_PORT% " | findstr "LISTENING" >nul
if not errorlevel 1 (
  echo [INFO] Port %FRONTEND_PORT% already in use. Opening browser...
  call :open_browser "%FRONTEND_URL%"
  exit /b 0
)

REM 5) Kill any stale process on the port (defensive — should be empty after step 4)
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":%FRONTEND_PORT% " ^| findstr LISTENING') do (
  echo [*] Killing stale process on port %FRONTEND_PORT%, PID=%%a
  taskkill /F /PID %%a >nul 2>&1
)

echo.
echo [*] Starting frontend (next dev) on port %FRONTEND_PORT% in a separate window ...
echo     Press Ctrl+C in the "%WINDOW_TITLE%" window to stop.
echo.

REM 6) Spawn the dev server in a SEPARATE labeled window
start "%WINDOW_TITLE%" cmd /k "%PM_CMD% run dev"

REM 7) Poll the port in the LAUNCHER window until ready
set /a tries=0
:WAIT_LOOP
set /a tries+=1
if %tries% GTR 60 (
  echo [TIMEOUT] Server did not start within 60s. Check the "%WINDOW_TITLE%" window.
  pause
  exit /b 1
)
timeout /t 1 /nobreak >nul
netstat -ano | findstr ":%FRONTEND_PORT% " | findstr "LISTENING" >nul
if errorlevel 1 goto WAIT_LOOP

echo Server ready. Opening browser...
call :open_browser "%FRONTEND_URL%"
exit /b 0

REM === Browser opener: prefer Chrome, fall back to Edge, then default browser ===
:open_browser
set "URL=%~1"
set "CHROME="
for %%P in (
    "%ProgramFiles%\Google\Chrome\Application\chrome.exe"
    "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
    "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
    "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
    "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
) do (
    if not defined CHROME if exist %%~fP set "CHROME=%%~fP"
)

if defined CHROME (
    start "" "%CHROME%" --proxy-bypass-list="localhost;127.0.0.1;::1;*.local" "%URL%" >nul 2>&1
) else (
    start "" "%URL%" >nul 2>&1
)
exit /b 0
