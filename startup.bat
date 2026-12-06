@echo off
title ClipForge - Startup
setlocal enabledelayedexpansion

cls
echo ===========================================
echo    ClipForge - AI Highlight Finder
echo ===========================================
echo.
echo This will start:
echo   1. FastAPI backend  (port 8000)
echo   2. Vite frontend    (port 5173)
echo.
echo Press Ctrl+C to stop.
echo ===========================================
echo.

REM ── Free port 8000 if stale process holds it ──
echo [0/3] Checking port 8000...
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8000" ^| findstr "LISTENING"') do (
  echo   Killing stale process on port 8000 ^(PID %%a^)...
  taskkill /F /PID %%a >nul 2>&1
)
timeout /t 2 /nobreak >nul
echo   Port 8000 ready.
echo.

REM ── Backend ─────────────────────────────────
echo [1/3] Starting backend server (FastAPI on port 8000)...
REM Kill any orphaned CLOSE_WAIT/FIN_WAIT python holding 8000 before relaunch
for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":8000" ^| findstr "CLOSE_WAIT FIN_WAIT"') do taskkill /F /PID %%a >nul 2>&1
if exist backend\app\__pycache__ rmdir /s /q backend\app\__pycache__
REM Use explicit venv python (no 'activate' / PATH dependency).  The chain
REM previously used 'call .venv\Scripts\activate && python -m uvicorn' which
REM leaves a blank prompt if 'python' is not on PATH (your screenshot).
start "ClipForge - Backend" cmd /k "cd /d c:\Users\rayan\Desktop\trim\backend && (if not exist .venv\Scripts\python.exe (py -3 -m venv .venv 2>nul || python -m venv .venv)) && .venv\Scripts\python.exe -m pip install --quiet -r requirements.txt && echo Backend starting on http://127.0.0.1:8000 ... && .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000"
echo.

REM ── Frontend ────────────────────────────────
echo [2/3] Starting frontend (Vite on port 5173)...
start "ClipForge - Frontend" cmd /k "cd /d c:\Users\rayan\Desktop\trim\frontend && (if not exist node_modules call npm install) && call npm run dev"
echo.

REM ── Wait until backend answers before launching frontend ──
echo Waiting for backend to be ready...
:wait_backend
timeout /t 2 /nobreak >nul
curl -s http://127.0.0.1:8000/api/config >nul 2>&1
if errorlevel 1 goto wait_backend
echo   Backend ready.
echo.

REM ── Browser ─────────────────────────────────
echo [3/3] Opening browser in 2 seconds...
timeout /t 2 /nobreak >nul
start http://localhost:5173

echo.
echo ---------------------------------------------------------------------------
echo  Backend API  :  http://localhost:8000
echo  Frontend UI  :  http://localhost:5173
echo ---------------------------------------------------------------------------
echo.
echo Both servers are running in their own windows.
echo Close those windows (or press Ctrl+C inside them) to stop the servers.
echo.
pause
