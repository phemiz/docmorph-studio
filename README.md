# DocMorph Studio

High-fidelity bidirectional document conversion & visual fidelity inspection desktop studio (**Any Document ↔ PDF**), built with **FastAPI + PyMuPDF + RapidOCR + React + PyWebView**.

## Project Links
- **Live interface preview:** https://docmorph-studio.vercel.app/ (the hosted interface currently reports **Engine Offline**; cloud conversion is not yet available)
- **Project article:** [Building a Document Conversion and Visual-Fidelity Workspace](docs/docmorph-studio-project-article.md)
- **Source code:** https://github.com/phemiz/docmorph-studio

## Features
- **Bidirectional Conversion:** Convert `.docx`, `.doc`, `.odt`, `.rtf`, `.html`, `.md`, `.txt`, `.csv`, `.json`, `.xml`, `.log`, `.pptx`, `.ppt`, `.ppsx`, `.pps`, `.potx`, `.pptm`, `.odp`, `.xlsx`, `.epub`, `.cdr`, `.cdt`, `.cmx`, `.svg`, `.psd`, `.psb`, `.jpg`, `.jpeg`, `.png`, `.webp`, `.bmp`, `.tif`, `.tiff`, and `.gif` ↔ `.pdf`, `.docx`, `.odt`, `.rtf`, `.html`, `.md`, `.txt`, `.pptx`, `.ppt`, `.psd`, `.svg`, `.cdr`.
- **High-Fidelity Style & Background Preservation:** Extracts and preserves font families (with Windows font detection & overrides), fractional font sizes (`pt`), bold/italic/underline/strikethrough, text colors, highlights, table cell shading, and full-page backgrounds.
- **3 Conversion Profiles:** `Exact Replica`, `Editable Flow`, and `OCR Scan` (RapidOCR with font-size & color sampling for scanned PDFs).
- **Studio Inspector & Split Previewer:** Side-by-side synchronized preview, Overlay Compare slider, Visual Fidelity Score (`%`), Batch Queue (`.zip` export), and persistent History.
- **Light & Dark Modes:** `Daylight Paper` and `Midnight Studio`.

## Project Structure
- `backend/` — FastAPI engine, converters, inspector, fidelity scorer, and pytest suite
- `frontend/` — React + TypeScript + Tailwind CSS Studio UI
- `desktop/` — PyWebView native window launcher, icon generator, PyInstaller specs, and Inno Setup installer script
- `release/` — Built Windows deliverables (`DocMorph-Studio-Setup.exe` & `DocMorphStudio-Portable.exe`, git-ignored)

## Local Development
```powershell
# Quick launch (starts backend + frontend + browser)
.\\start-app.bat
```
Or run manually:
```powershell
# Backend
cd backend
.\\.venv\\Scripts\\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000

# Frontend
cd frontend
npm.cmd run dev
```

## Build Windows Executables (`.exe` + Setup Installer)
Requires Python 3.12, Node.js, `desktop/requirements-desktop.txt` (`pyinstaller`, `pywebview`), and Inno Setup 6 (`JRSoftware.InnoSetup`):
```powershell
powershell -ExecutionPolicy Bypass -File .\\desktop\\build_windows.ps1
```
Outputs in `release/`:
- `release\\DocMorph-Studio-Setup.exe` — Standard Windows Setup Installer (Start Menu, Desktop shortcut, Uninstaller)
- `release\\DocMorphStudio-Portable.exe` — Standalone single-file portable executable

## Cross-OS & Mobile Expansion
- **Windows / macOS / Linux Desktop:** Bundle `frontend/dist` + Python engine via PyWebView or Tauri 2.0 (replace Windows COM with LibreOffice on macOS/Linux).
- **Android / iOS Mobile:** Wrap `frontend/` with Capacitor or Tauri 2.0 Mobile and connect to the containerized backend (`Dockerfile`) over HTTPS.

## Testing
```powershell
cd backend
.\\.venv\\Scripts\\python.exe -m pytest tests\\test_conversions.py -v
```
