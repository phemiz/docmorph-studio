from __future__ import annotations
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

DESKTOP_DIR = Path(__file__).resolve().parent
REPO_ROOT = DESKTOP_DIR.parent
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"
ICON_PATH = DESKTOP_DIR / "assets" / "icon.ico"


def gather_bundle_items():
    datas = [
        (str(FRONTEND_DIST), "frontend_dist"),
        (str(ICON_PATH), "assets"),
    ]
    binaries = []
    hiddenimports = [
        "uvicorn.logging",
        "uvicorn.loops",
        "uvicorn.loops.auto",
        "uvicorn.protocols",
        "uvicorn.protocols.http",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan",
        "uvicorn.lifespan.on",
        "multipart",
        "python_multipart",
        "win32com",
        "win32com.client",
        "pythoncom",
        "pywintypes",
        "odf",
        "odf.opendocument",
        "odf.text",
        "odf.style",
        "odf.teletype",
        "striprtf",
        "striprtf.striprtf",
        "ebooklib",
        "ebooklib.epub",
        "openpyxl",
        "lxml",
        "lxml.etree",
        "lxml._elementpath",
        "markdown",
        "bs4",
        "PIL",
        "numpy",
    ]

    for pkg in ("rapidocr_onnxruntime", "onnxruntime", "cv2", "pdf2docx", "pymupdf", "psd_tools", "pytoshop", "webview", "pythonnet", "clr_loader"):
        try:
            d, b, h = collect_all(pkg)
            datas.extend(d)
            binaries.extend(b)
            hiddenimports.extend(h)
        except Exception:
            pass

    for pkg in ("docx", "pptx"):
        try:
            datas.extend(collect_data_files(pkg))
        except Exception:
            pass

    try:
        hiddenimports.extend(collect_submodules("app"))
    except Exception:
        pass

    return datas, binaries, list(dict.fromkeys(hiddenimports))
