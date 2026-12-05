from pathlib import Path
import os
import sys


def _resolve_resource_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent


def _resolve_data_dir(base_dir: Path) -> Path:
    override = os.environ.get("DOCMORPH_DATA_DIR")
    if override:
        return Path(override)

    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        # Allow true portable data folder if requested or portable.flag sits next to the exe
        if os.environ.get("DOCMORPH_PORTABLE") == "1" or (exe_dir / "portable.flag").exists():
            candidate = exe_dir / "data"
            try:
                candidate.mkdir(parents=True, exist_ok=True)
                probe = candidate / ".write_test"
                probe.write_text("ok", encoding="utf-8")
                probe.unlink(missing_ok=True)
                return candidate
            except Exception:
                pass
        local_app_data = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return local_app_data / "DocMorphStudio" / "data"

    return base_dir / "data"


BASE_DIR = Path(__file__).resolve().parent.parent
RESOURCE_DIR = _resolve_resource_dir()
FRONTEND_DIST_DIR = (
    RESOURCE_DIR / "frontend_dist"
    if (RESOURCE_DIR / "frontend_dist" / "index.html").is_file()
    else BASE_DIR.parent / "frontend" / "dist"
)
DATA_DIR = _resolve_data_dir(BASE_DIR)
UPLOADS_DIR = DATA_DIR / "uploads"
OUTPUTS_DIR = DATA_DIR / "outputs"
PREVIEWS_DIR = DATA_DIR / "previews"
TEMP_DIR = DATA_DIR / "temp"
HISTORY_FILE = DATA_DIR / "history.json"
JOBS_FILE = DATA_DIR / "jobs.json"

for _d in (DATA_DIR, UPLOADS_DIR, OUTPUTS_DIR, PREVIEWS_DIR, TEMP_DIR):
    _d.mkdir(parents=True, exist_ok=True)

CHROME_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
]

EDGE_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
]

LIBREOFFICE_PATHS = [
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
]

WINDOWS_FONTS_DIR = Path(r"C:\Windows\Fonts")

SUPPORTED_INPUT_FORMATS = [
    "pdf", "docx", "doc", "odt", "rtf",
    "html", "htm", "md", "txt", "csv", "json", "xml", "log",
    "pptx", "xlsx", "epub"
]

PDF_OUTPUT_FORMATS = ["pdf"]
DOC_OUTPUT_FORMATS = ["docx", "odt", "rtf", "html", "md", "txt", "pptx"]
ALL_OUTPUT_FORMATS = ["pdf", "docx", "odt", "rtf", "html", "md", "txt", "pptx"]

FORMAT_MATRIX = {
    "pdf": ["docx", "odt", "rtf", "html", "md", "txt", "pptx"],
    "docx": ["pdf", "odt", "rtf", "html", "md", "txt"],
    "doc": ["pdf", "docx", "odt", "rtf", "html", "md", "txt"],
    "odt": ["pdf", "docx", "rtf", "html", "md", "txt"],
    "rtf": ["pdf", "docx", "odt", "html", "md", "txt"],
    "html": ["pdf", "docx", "odt", "rtf", "md", "txt"],
    "htm": ["pdf", "docx", "odt", "rtf", "md", "txt"],
    "md": ["pdf", "docx", "odt", "rtf", "html", "txt"],
    "txt": ["pdf", "docx", "odt", "rtf", "html", "md"],
    "csv": ["pdf", "docx", "html", "txt", "md"],
    "json": ["pdf", "html", "txt", "md", "docx"],
    "xml": ["pdf", "html", "txt", "md", "docx"],
    "log": ["pdf", "html", "txt", "md", "docx"],
    "pptx": ["pdf", "docx", "html", "txt"],
    "xlsx": ["pdf", "html", "txt", "md", "docx"],
    "epub": ["pdf", "docx", "html", "md", "txt"],
}
