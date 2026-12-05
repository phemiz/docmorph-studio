@echo off
title DocMorph Studio Launcher
echo Starting DocMorph Studio Backend (127.0.0.1:8000)...
start "DocMorph Backend" cmd /k "cd /d "%~dp0backend" && .venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000"

echo Starting DocMorph Studio Frontend (localhost:5173)...
start "DocMorph Frontend" cmd /k "cd /d "%~dp0frontend" && npm.cmd run dev -- --host 127.0.0.1 --port 5173"

timeout /t 3 /nobreak >nul
start "" "http://localhost:5173"
echo DocMorph Studio launched at http://localhost:5173
