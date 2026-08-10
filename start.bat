@echo off
REM =====================================================
REM  OPCG-海贼王卡牌库 - One-click Launcher (Go binary)
REM
REM  This file is GENERATED from _shared\launchers\_start-go.bat.template.
REM  DO NOT EDIT - edit the template instead and re-run:
REM     powershell -ExecutionPolicy Bypass -File ..\_shared\launchers\_sync.ps1 -Project op-tcg-db
REM
REM  Behavior:
REM    1. Verify the Go binary exists
REM    2. If port already in use: just open the browser (another instance running)
REM    3. Otherwise: spawn the binary in a SEPARATE labeled window
REM    4. Poll the port with netstat until ready, then open browser and exit
REM
REM  Press Ctrl+C in the "OPCG Server" window to stop the server.
REM =====================================================

chcp 65001 >nul
setlocal EnableDelayedExpansion

set FRONTEND_PORT=8130
set FRONTEND_URL=http://localhost:8130/
set WINDOW_TITLE=OPCG Server
set PROJECT_NAME=OPCG-海贼王卡牌库
set BINARY=op.exe

cd /d "%~dp0"

echo.
echo ============================================
echo  %PROJECT_NAME% - One-click Launcher
echo  Frontend: %FRONTEND_URL%
echo  Binary:   %BINARY%
echo ============================================
echo.

REM 1) Check the binary
if not exist "%BINARY%" (
  echo [ERROR] %BINARY% not found. Re-download or rebuild from main.go.
  pause
  exit /b 1
)
echo [OK] Binary present: %BINARY%

REM 2) If port is already in use, just open the browser (another instance running)
netstat -ano | findstr ":%FRONTEND_PORT% " | findstr "LISTENING" >nul
if not errorlevel 1 (
  echo [INFO] Port %FRONTEND_PORT% already in use. Opening browser...
  call :open_browser "%FRONTEND_URL%"
  exit /b 0
)

REM 3) Kill any stale process on the port (defensive)
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":%FRONTEND_PORT% " ^| findstr LISTENING') do (
  echo [*] Killing stale process on port %FRONTEND_PORT%, PID=%%a
  taskkill /F /PID %%a >nul 2>&1
)

echo.
echo [*] Starting server in a separate window...
echo     Press Ctrl+C in the "%WINDOW_TITLE%" window to stop.
echo.

REM 4) Spawn the server in a SEPARATE labeled window
start "%WINDOW_TITLE%" cmd /k "%BINARY%"

REM 5) Poll the port in the LAUNCHER window until ready
set /a tries=0
:WAIT_LOOP
set /a tries+=1
if %tries% GTR 30 (
  echo [TIMEOUT] Server did not start within 30s. Check the "%WINDOW_TITLE%" window.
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
