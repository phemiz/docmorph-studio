from __future__ import annotations
import glob
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.config import CHROME_PATHS, EDGE_PATHS, LIBREOFFICE_PATHS

# Serialize COM calls across background jobs to avoid Office COM cross-thread contention
_COM_LOCK = threading.Lock()


def find_edge_exe() -> Optional[str]:
    for p in EDGE_PATHS:
        if os.path.isfile(p):
            return p
    return shutil.which("msedge") or shutil.which("msedge.exe")


def find_libreoffice_exe() -> Optional[str]:
    for p in LIBREOFFICE_PATHS:
        if os.path.isfile(p):
            return p
    return shutil.which("soffice") or shutil.which("soffice.exe") or shutil.which("libreoffice")


def find_chrome_exe() -> Optional[str]:
    for p in CHROME_PATHS:
        if os.path.isfile(p):
            return p
    found = shutil.which("chrome") or shutil.which("chrome.exe") or shutil.which("google-chrome") or shutil.which("chromium")
    if found:
        return found
    # Fallback to Microsoft Edge (built into Windows 10/11) which shares Chromium --print-to-pdf flags
    return find_edge_exe()


def html_to_pdf_chrome(html_path: Path, pdf_path: Path, timeout: int = 60) -> None:
    chrome = find_chrome_exe()
    if not chrome:
        raise RuntimeError("Neither Google Chrome nor Microsoft Edge headless browser was found on this machine.")

    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    if pdf_path.exists():
        pdf_path.unlink()

    with tempfile.TemporaryDirectory(prefix="docmorph_chrome_") as user_data_dir:
        file_uri = html_path.resolve().as_uri()
        cmd = [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--allow-file-access-from-files",
            "--no-pdf-header-footer",
            f"--user-data-dir={user_data_dir}",
            f"--print-to-pdf={str(pdf_path.resolve())}",
            file_uri,
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if not pdf_path.exists() or pdf_path.stat().st_size == 0:
            raise RuntimeError(
                f"Chrome headless failed to produce PDF (code {proc.returncode}): {proc.stderr or proc.stdout}"
            )


def libreoffice_convert(input_path: Path, output_path: Path, target_ext: str, timeout: int = 90) -> None:
    soffice = find_libreoffice_exe()
    if not soffice:
        raise RuntimeError("LibreOffice (soffice) executable not found.")
    target_ext = target_ext.lower().lstrip(".")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="docmorph_lo_") as tmpdir:
        tmp_out = Path(tmpdir)
        cmd = [
            soffice,
            "--headless",
            "--norestore",
            "--convert-to",
            target_ext,
            "--outdir",
            str(tmp_out),
            str(input_path.resolve()),
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        produced = tmp_out / f"{input_path.stem}.{target_ext}"
        if not produced.exists():
            candidates = list(tmp_out.glob(f"*.{target_ext}"))
            produced = candidates[0] if candidates else produced
        if not produced.exists() or produced.stat().st_size == 0:
            raise RuntimeError(f"LibreOffice failed ({proc.returncode}): {proc.stderr or proc.stdout}")
        if output_path.exists():
            output_path.unlink()
        shutil.move(str(produced), str(output_path))


def _is_com_progid_installed(prog_id: str) -> bool:
    if os.name != "nt":
        return False
    try:
        import win32com.client  # noqa: F401
        import winreg
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog_id):
            return True
    except Exception:
        return False


def _is_word_com_installed() -> bool:
    return _is_com_progid_installed("Word.Application")


def word_convert(input_path: Path, output_path: Path, target_ext: str) -> None:
    """
    Convert documents via Microsoft Word COM (Word.Application), falling back to LibreOffice if installed.
    Supports exporting to PDF (.pdf) or saving as .docx, .doc, .rtf, .odt, .html, .txt.
    """
    if not _is_word_com_installed():
        if find_libreoffice_exe():
            libreoffice_convert(input_path, output_path, target_ext)
            return
        raise RuntimeError("Microsoft Word COM is not installed on this machine.")

    import pythoncom
    import win32com.client

    target_ext = target_ext.lower().lstrip(".")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        output_path.unlink()

    wd_format_map = {
        "docx": 16,   # wdFormatXMLDocument
        "doc": 0,     # wdFormatDocument
        "rtf": 6,     # wdFormatRTF
        "odt": 23,    # wdFormatOpenDocumentText
        "html": 10,   # wdFormatFilteredHTML
        "htm": 10,
        "txt": 7,     # wdFormatUnicodeText
    }

    with _COM_LOCK:
        pythoncom.CoInitialize()
        word = None
        doc = None
        try:
            word = win32com.client.DispatchEx("Word.Application")
            word.Visible = False
            word.DisplayAlerts = 0
            try:
                word.Options.SaveNormalPrompt = False
            except Exception:
                pass

            # Ensure background colors & images print when exporting to PDF
            try:
                word.Options.PrintBackgrounds = True
            except Exception:
                pass

            doc = word.Documents.Open(
                str(input_path.resolve()),
                ConfirmConversions=False,
                ReadOnly=True,
                AddToRecentFiles=False,
            )

            # Also enable background shapes on active window/options if supported
            try:
                doc.Application.Options.PrintBackgrounds = True
            except Exception:
                pass

            if target_ext == "pdf":
                # ExportAsFixedFormat(OutputFileName, ExportFormat=17 (wdExportFormatPDF), ...)
                doc.ExportAsFixedFormat(
                    OutputFileName=str(output_path.resolve()),
                    ExportFormat=17,
                    OpenAfterExport=False,
                    OptimizeFor=0,
                    Range=0,
                    Item=0,
                    IncludeDocProps=True,
                    KeepIRM=True,
                    CreateBookmarks=1,
                    DocStructureTags=True,
                    BitmapMissingFonts=True,
                    UseISO19005_1=False,
                )
            elif target_ext in wd_format_map:
                doc.SaveAs2(
                    FileName=str(output_path.resolve()),
                    FileFormat=wd_format_map[target_ext],
                )
            else:
                raise ValueError(f"Unsupported Word COM target format: {target_ext}")
        finally:
            if doc is not None:
                try:
                    doc.Close(SaveChanges=False)
                except Exception:
                    pass
                doc = None
            if word is not None:
                try:
                    word.Quit(SaveChanges=False)
                except Exception:
                    pass
                word = None
            pythoncom.CoUninitialize()


def ppt_convert(input_path: Path, output_path: Path, target_ext: str) -> None:
    """Convert presentation formats (.ppt, .pptx, .ppsx, .pps, .potx, .pptm, .odp) via LibreOffice or PowerPoint COM."""
    target_ext = target_ext.lower().lstrip(".")
    if find_libreoffice_exe():
        try:
            libreoffice_convert(input_path, output_path, target_ext)
            if output_path.exists() and output_path.stat().st_size > 0:
                return
        except Exception:
            pass

    if not _is_com_progid_installed("PowerPoint.Application"):
        raise RuntimeError("Neither LibreOffice nor Microsoft PowerPoint COM is available on this machine.")

    import pythoncom
    import win32com.client

    pp_format_map = {
        "pdf": 32,   # ppSaveAsPDF
        "pptx": 24,  # ppSaveAsOpenXMLPresentation
        "ppt": 1,    # ppSaveAsPresentation
        "ppsx": 28,  # ppSaveAsOpenXMLShow
        "potx": 26,  # ppSaveAsOpenXMLTemplate
        "odp": 35,   # ppSaveAsOpenDocumentPresentation
    }
    if target_ext not in pp_format_map:
        raise ValueError(f"Unsupported PowerPoint COM target format: {target_ext}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        output_path.unlink()

    with _COM_LOCK:
        pythoncom.CoInitialize()
        app = None
        pres = None
        try:
            app = win32com.client.DispatchEx("PowerPoint.Application")
            try:
                app.DisplayAlerts = 1  # ppAlertsNone
            except Exception:
                pass
            pres = app.Presentations.Open(str(input_path.resolve()), ReadOnly=True, Untitled=False, WithWindow=False)
            pres.SaveAs(str(output_path.resolve()), pp_format_map[target_ext])
        finally:
            if pres is not None:
                try:
                    pres.Close()
                except Exception:
                    pass
                pres = None
            if app is not None:
                try:
                    app.Quit()
                except Exception:
                    pass
                app = None
            pythoncom.CoUninitialize()


def ppt_to_pdf_com(input_path: Path, pdf_path: Path) -> None:
    ppt_convert(input_path, pdf_path, "pdf")


def find_coreldraw_exe() -> Optional[str]:
    if os.name == "nt":
        try:
            import winreg
            for key_path in (
                r"CLSID\{ED740002-0830-48CB-98A7-AA817C56004F}\LocalServer32",
            ):
                try:
                    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, key_path) as k:
                        val, _ = winreg.QueryValueEx(k, "")
                        exe = val.strip().split("/")[0].strip().strip('"')
                        if exe and os.path.isfile(exe):
                            return exe
                except Exception:
                    pass
            # Also check any CorelDRAW version ProgramsDir
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Corel\CorelDRAW") as base:
                    i = 0
                    while True:
                        try:
                            ver = winreg.EnumKey(base, i)
                            i += 1
                            with winreg.OpenKey(base, ver) as vk:
                                pdir, _ = winreg.QueryValueEx(vk, "ProgramsDir")
                                cand = os.path.join(pdir, "CorelDRW.exe")
                                if os.path.isfile(cand):
                                    return cand
                        except OSError:
                            break
            except Exception:
                pass
        except Exception:
            pass
    for p in (
        r"C:\Program Files\Corel\CorelDRAW Graphics Suite\26\Programs64\CorelDRW.exe",
        r"C:\Program Files\Corel\CorelDRAW Graphics Suite\25\Programs64\CorelDRW.exe",
        r"C:\Program Files\Corel\CorelDRAW Graphics Suite\24\Programs64\CorelDRW.exe",
    ):
        if os.path.isfile(p):
            return p
    return shutil.which("CorelDRW") or shutil.which("CorelDRW.exe")


def open_in_coreldraw(file_path: Path) -> None:
    exe = find_coreldraw_exe()
    if not exe:
        raise RuntimeError("CorelDRAW executable (CorelDRW.exe) was not found on this machine.")
    subprocess.Popen([exe, str(file_path.resolve())])


def _find_windows_app_exe(exe_names: List[str], extra_globs: List[str]) -> Optional[str]:
    """Locate a Windows desktop executable via App Paths registry, Program Files globs, and PATH."""
    if os.name == "nt":
        try:
            import winreg
            for exe_name in exe_names:
                for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                    for reg_sub in (
                        rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}",
                        rf"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}",
                    ):
                        try:
                            with winreg.OpenKey(hive, reg_sub) as k:
                                val, _ = winreg.QueryValueEx(k, "")
                                cand = val.strip().strip('"')
                                if cand and os.path.isfile(cand):
                                    return cand
                        except OSError:
                            pass
        except Exception:
            pass

    for pattern in extra_globs:
        expanded = os.path.expandvars(pattern)
        matches = sorted(glob.glob(expanded), reverse=True)
        for m in matches:
            if os.path.isfile(m):
                return m

    for exe_name in exe_names:
        found = shutil.which(exe_name)
        if found:
            return found
    return None


def find_photoshop_exe() -> Optional[str]:
    return _find_windows_app_exe(
        ["Photoshop.exe"],
        [
            r"C:\Program Files\Adobe\Adobe Photoshop*\Photoshop.exe",
            r"C:\Program Files (x86)\Adobe\Adobe Photoshop*\Photoshop.exe",
        ],
    )


def find_word_exe() -> Optional[str]:
    return _find_windows_app_exe(
        ["WINWORD.EXE"],
        [
            r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE",
            r"C:\Program Files (x86)\Microsoft Office\root\Office16\WINWORD.EXE",
            r"C:\Program Files\Microsoft Office\Office*\WINWORD.EXE",
            r"C:\Program Files (x86)\Microsoft Office\Office*\WINWORD.EXE",
        ],
    )


def find_powerpoint_exe() -> Optional[str]:
    return _find_windows_app_exe(
        ["POWERPNT.EXE"],
        [
            r"C:\Program Files\Microsoft Office\root\Office16\POWERPNT.EXE",
            r"C:\Program Files (x86)\Microsoft Office\root\Office16\POWERPNT.EXE",
            r"C:\Program Files\Microsoft Office\Office*\POWERPNT.EXE",
            r"C:\Program Files (x86)\Microsoft Office\Office*\POWERPNT.EXE",
        ],
    )


def find_inkscape_exe() -> Optional[str]:
    return _find_windows_app_exe(
        ["inkscape.exe"],
        [
            r"C:\Program Files\Inkscape\bin\inkscape.exe",
            r"C:\Program Files\Inkscape\inkscape.exe",
            r"C:\Program Files (x86)\Inkscape\bin\inkscape.exe",
            r"%LOCALAPPDATA%\Programs\Inkscape\bin\inkscape.exe",
        ],
    )


def find_gimp_exe() -> Optional[str]:
    return _find_windows_app_exe(
        ["gimp-3.0.exe", "gimp-2.10.exe", "gimp.exe"],
        [
            r"C:\Program Files\GIMP 3*\bin\gimp-*.exe",
            r"C:\Program Files\GIMP 2\bin\gimp-*.exe",
            r"%LOCALAPPDATA%\Programs\GIMP 2\bin\gimp-*.exe",
            r"%LOCALAPPDATA%\Programs\GIMP 3*\bin\gimp-*.exe",
        ],
    )


def find_illustrator_exe() -> Optional[str]:
    return _find_windows_app_exe(
        ["Illustrator.exe"],
        [
            r"C:\Program Files\Adobe\Adobe Illustrator*\Support Files\Contents\Windows\Illustrator.exe",
            r"C:\Program Files\Adobe\Adobe Illustrator*\Illustrator.exe",
        ],
    )


def find_affinity_designer_exe() -> Optional[str]:
    return _find_windows_app_exe(
        ["Designer.exe"],
        [
            r"C:\Program Files\Affinity\Designer 2\Designer.exe",
            r"C:\Program Files\Affinity\Designer\Designer.exe",
            r"%LOCALAPPDATA%\Microsoft\WindowsApps\AffinityDesigner2.exe",
        ],
    )


def find_wps_writer_exe() -> Optional[str]:
    return _find_windows_app_exe(
        ["wps.exe"],
        [
            r"%LOCALAPPDATA%\Kingsoft\WPS Office\*\office6\wps.exe",
            r"C:\Program Files\Kingsoft\WPS Office\*\office6\wps.exe",
            r"C:\Program Files (x86)\Kingsoft\WPS Office\*\office6\wps.exe",
        ],
    )


def find_paintnet_exe() -> Optional[str]:
    return _find_windows_app_exe(
        ["paintdotnet.exe", "PaintDotNet.exe"],
        [
            r"C:\Program Files\paint.net\paintdotnet.exe",
            r"C:\Program Files\Paint.NET\PaintDotNet.exe",
        ],
    )


def find_excel_exe() -> Optional[str]:
    return _find_windows_app_exe(
        ["EXCEL.EXE"],
        [
            r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE",
            r"C:\Program Files (x86)\Microsoft Office\root\Office16\EXCEL.EXE",
            r"C:\Program Files\Microsoft Office\Office*\EXCEL.EXE",
            r"C:\Program Files (x86)\Microsoft Office\Office*\EXCEL.EXE",
        ],
    )


_ONLINE_TARGETS: List[Dict[str, Any]] = [
    {
        "id": "vectorpea",
        "name": "Vectorpea",
        "mode": "online",
        "installed": True,
        "description": "Online vector editor — opens multi-page vector PDF / SVG / CDR layers",
        "url": "https://www.vectorpea.com/",
        "formats": ["svg", "pdf", "cdr", "ai", "eps"],
    },
    {
        "id": "photopea",
        "name": "Photopea",
        "mode": "online",
        "installed": True,
        "description": "Online layered PSD / multi-page PDF / SVG / image editor",
        "url": "https://www.photopea.com/",
        "formats": ["psd", "psb", "svg", "pdf", "jpg", "jpeg", "png", "webp"],
    },
    {
        "id": "boxy_svg",
        "name": "Boxy SVG",
        "mode": "online",
        "installed": True,
        "description": "Clean online SVG vector graphics editor",
        "url": "https://boxy-svg.com/app",
        "formats": ["svg"],
    },
    {
        "id": "canva",
        "name": "Canva",
        "mode": "online",
        "installed": True,
        "description": "Import multi-page PDF, PPTX, DOCX, or SVG designs into Canva",
        "url": "https://www.canva.com/",
        "formats": ["pdf", "svg", "pptx", "docx", "jpg", "jpeg", "png"],
    },
    {
        "id": "figma",
        "name": "Figma",
        "mode": "online",
        "installed": True,
        "description": "Import multi-page PDF frames or SVG vectors into Figma",
        "url": "https://www.figma.com/",
        "formats": ["svg", "pdf", "jpg", "jpeg", "png"],
    },
    {
        "id": "google_docs",
        "name": "Google Docs",
        "mode": "online",
        "installed": True,
        "description": "Edit structured multi-page DOCX online in Google Docs",
        "url": "https://docs.google.com/document/",
        "formats": ["docx", "doc", "odt", "rtf", "txt", "html", "pdf"],
    },
    {
        "id": "google_slides",
        "name": "Google Slides",
        "mode": "online",
        "installed": True,
        "description": "Edit multi-slide PPTX presentations online in Google Slides",
        "url": "https://docs.google.com/presentation/",
        "formats": ["pptx", "ppt", "ppsx", "odp", "pdf"],
    },
    {
        "id": "google_sheets",
        "name": "Google Sheets",
        "mode": "online",
        "installed": True,
        "description": "Open spreadsheets and tables online in Google Sheets",
        "url": "https://docs.google.com/spreadsheets/",
        "formats": ["xlsx", "csv"],
    },
    {
        "id": "office_online",
        "name": "Microsoft 365 Online",
        "mode": "online",
        "installed": True,
        "description": "Open multi-page Word, PowerPoint, or Excel documents on the web",
        "url": "https://www.office.com/",
        "formats": ["docx", "pptx", "xlsx", "pdf"],
    },
]


def get_open_targets_for_ext(ext: str) -> List[Dict[str, Any]]:
    ext_clean = (ext or "").lower().lstrip(".")

    offline_specs: List[Dict[str, Any]] = [
        {
            "id": "coreldraw",
            "name": "CorelDRAW",
            "exe": find_coreldraw_exe(),
            "description": "Exports 1:1 multi-page vector PDF (separate Page tabs & live text)",
            "formats": ["svg", "cdr", "cdt", "cmx", "pdf", "psd", "eps", "ai", "docx", "pptx", "jpg", "png"],
        },
        {
            "id": "illustrator",
            "name": "Adobe Illustrator",
            "exe": find_illustrator_exe(),
            "description": "Exports 1:1 multi-artboard vector PDF with editable paths & fonts",
            "formats": ["svg", "pdf", "cdr", "eps", "ai", "psd"],
        },
        {
            "id": "affinity_designer",
            "name": "Affinity Designer",
            "exe": find_affinity_designer_exe(),
            "description": "Exports 1:1 multi-page vector PDF with distinct artboards",
            "formats": ["svg", "pdf", "psd", "eps", "ai"],
        },
        {
            "id": "inkscape",
            "name": "Inkscape",
            "exe": find_inkscape_exe(),
            "description": "Exports multi-page vector PDF or crisp SVG layers",
            "formats": ["svg", "pdf", "cdr", "png"],
        },
        {
            "id": "word",
            "name": "Microsoft Word",
            "exe": find_word_exe(),
            "description": "Exports multi-page DOCX preserving page breaks & orientations",
            "formats": ["docx", "doc", "rtf", "odt", "html", "txt", "pdf"],
        },
        {
            "id": "libreoffice",
            "name": "LibreOffice Writer",
            "exe": find_libreoffice_exe(),
            "description": "Exports multi-page DOCX with explicit section & page breaks",
            "formats": ["odt", "docx", "doc", "rtf", "pdf", "html", "txt"],
        },
        {
            "id": "wps_writer",
            "name": "WPS Writer",
            "exe": find_wps_writer_exe(),
            "description": "Exports structured multi-page DOCX for WPS Office",
            "formats": ["docx", "doc", "rtf", "odt", "pdf", "txt"],
        },
        {
            "id": "powerpoint",
            "name": "Microsoft PowerPoint",
            "exe": find_powerpoint_exe(),
            "description": "Exports multi-slide PPTX (1 original page -> 1 editable slide)",
            "formats": ["pptx", "ppt", "ppsx", "odp", "pdf"],
        },
        {
            "id": "libreoffice_impress",
            "name": "LibreOffice Impress",
            "exe": find_libreoffice_exe(),
            "description": "Exports multi-slide PPTX mapping each page 1:1 to a slide",
            "formats": ["pptx", "ppt", "ppsx", "odp", "pdf"],
        },
        {
            "id": "excel",
            "name": "Microsoft Excel",
            "exe": find_excel_exe(),
            "description": "Open spreadsheets cleanly in Microsoft Excel",
            "formats": ["xlsx", "csv"],
        },
        {
            "id": "photoshop",
            "name": "Adobe Photoshop",
            "exe": find_photoshop_exe(),
            "description": "Exports multi-page PDF / PSD so every page opens as an artboard",
            "formats": ["psd", "psb", "jpg", "jpeg", "png", "tif", "tiff", "pdf", "svg"],
        },
        {
            "id": "gimp",
            "name": "GIMP",
            "exe": find_gimp_exe(),
            "description": "Exports multi-page PDF / layered raster for page-by-page editing",
            "formats": ["psd", "png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff", "pdf", "svg"],
        },
        {
            "id": "paintnet",
            "name": "Paint.NET",
            "exe": find_paintnet_exe(),
            "description": "Exports 300 DPI page-numbered PNG bundle (page_1.png, page_2.png...)",
            "formats": ["png", "jpg", "jpeg", "bmp", "tif", "tiff", "pdf", "svg"],
        },
        {
            "id": "system_default",
            "name": "Default Windows App",
            "exe": "__os_startfile__",
            "description": "Open converted file with your OS default handler",
            "formats": ["*"],
        },
    ]

    targets: List[Dict[str, Any]] = []
    for spec in offline_specs:
        installed = spec["exe"] is not None
        fmts = spec["formats"]
        supports_ext = ("*" in fmts) or (ext_clean in fmts)
        recommended = bool(installed and ext_clean in fmts and spec["id"] != "system_default")
        targets.append({
            "id": spec["id"],
            "name": spec["name"],
            "mode": "offline",
            "installed": installed,
            "recommended": recommended,
            "description": spec["description"],
            "url": None,
            "formats": fmts,
            "supports_ext": supports_ext,
        })

    for spec in _ONLINE_TARGETS:
        fmts = spec["formats"]
        supports_ext = ext_clean in fmts
        targets.append({
            "id": spec["id"],
            "name": spec["name"],
            "mode": "online",
            "installed": True,
            "recommended": supports_ext,
            "description": spec["description"],
            "url": spec["url"],
            "formats": fmts,
            "supports_ext": supports_ext,
        })

    # Sort recommended & installed matches near the top within offline/online groups
    targets.sort(
        key=lambda t: (
            0 if t["mode"] == "offline" else 1,
            0 if t["recommended"] else (1 if t["supports_ext"] else 2),
            0 if t["installed"] else 1,
        )
    )
    for t in targets:
        t.pop("supports_ext", None)
    return targets


_OFFLINE_FINDERS = {
    "coreldraw": ("CorelDRAW", find_coreldraw_exe),
    "illustrator": ("Adobe Illustrator", find_illustrator_exe),
    "affinity_designer": ("Affinity Designer", find_affinity_designer_exe),
    "inkscape": ("Inkscape", find_inkscape_exe),
    "word": ("Microsoft Word", find_word_exe),
    "libreoffice": ("LibreOffice Writer", find_libreoffice_exe),
    "wps_writer": ("WPS Writer", find_wps_writer_exe),
    "powerpoint": ("Microsoft PowerPoint", find_powerpoint_exe),
    "libreoffice_impress": ("LibreOffice Impress", find_libreoffice_exe),
    "excel": ("Microsoft Excel", find_excel_exe),
    "photoshop": ("Adobe Photoshop", find_photoshop_exe),
    "gimp": ("GIMP", find_gimp_exe),
    "paintnet": ("Paint.NET", find_paintnet_exe),
    "system_default": ("Default Windows App", None),
}


def get_offline_app_info(app_id: str) -> Tuple[str, Optional[str]]:
    """Return (display_name, exe_path_or_None) for an offline desktop app_id."""
    if app_id not in _OFFLINE_FINDERS:
        raise ValueError(f"Unknown desktop app_id: '{app_id}'")
    display_name, finder = _OFFLINE_FINDERS[app_id]
    if app_id == "system_default":
        return display_name, "__os_startfile__"
    return display_name, (finder() if finder else None)


def launch_offline_app(file_path: Path | List[Path], app_id: str) -> str:
    """Launch an installed offline desktop application with one or more target files. Returns app display name."""
    paths = file_path if isinstance(file_path, list) else [file_path]
    resolved_args = [str(p.resolve()) for p in paths]

    if app_id == "system_default":
        if os.name == "nt":
            os.startfile(resolved_args[0])  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", resolved_args[0]])
        return "Default Windows App"

    display_name, exe = get_offline_app_info(app_id)
    if not exe:
        raise RuntimeError(f"{display_name} is not installed on this machine.")

    extra_flags: List[str] = []
    if app_id == "libreoffice":
        extra_flags = ["--writer"]
    elif app_id == "libreoffice_impress":
        extra_flags = ["--impress"]

    subprocess.Popen([exe, *extra_flags, *resolved_args])
    return display_name


def get_online_target(app_id: str) -> Optional[Dict[str, Any]]:
    for spec in _ONLINE_TARGETS:
        if spec["id"] == app_id:
            return spec
    return None


def _list_corel_pids() -> set[int]:
    if os.name != "nt":
        return set()
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq CorelDRW.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        pids: set[int] = set()
        for line in proc.stdout.splitlines():
            parts = [p.strip().strip('"') for p in line.split(",")]
            if len(parts) >= 2 and parts[0].lower() == "coreldrw.exe" and parts[1].isdigit():
                pids.add(int(parts[1]))
        return pids
    except Exception:
        return set()


def _kill_pids(pids: set[int]) -> None:
    for pid in pids:
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            pass


def coreldraw_convert(input_path: Path, output_path: Path, target_ext: str) -> None:
    """Convert CorelDRAW files (.cdr, .cdt, .cmx) to PDF or import PDF to .cdr via CorelDRAW COM."""
    if not _is_com_progid_installed("CorelDRAW.Application"):
        raise RuntimeError("CorelDRAW COM is not installed on this machine.")

    import pythoncom
    import win32com.client

    target_ext = target_ext.lower().lstrip(".")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        output_path.unlink()

    with _COM_LOCK:
        pythoncom.CoInitialize()
        app = None
        doc = None
        launched_new = False
        pre_pids = _list_corel_pids()
        try:
            for prog_id in ("CorelDRAW.Application", "CorelDRAW.Application.26"):
                try:
                    app = win32com.client.GetActiveObject(prog_id)
                    break
                except Exception:
                    app = None

            if app is None:
                # Run DispatchEx on a short 15s bounded thread so CorelDRAW never hangs for 120s
                dispatch_box: Dict[str, object] = {}

                def _try_dispatch():
                    import pythoncom as _pc
                    import win32com.client as _w32
                    _pc.CoInitialize()
                    try:
                        obj = _w32.DispatchEx("CorelDRAW.Application")
                        # Marshal interface pointer across apartment threads
                        dispatch_box["stream"] = _pc.CoMarshalInterThreadInterfaceInStream(_pc.IID_IDispatch, obj._oleobj_)
                    except Exception as exc:
                        dispatch_box["error"] = exc
                    finally:
                        _pc.CoUninitialize()

                t = threading.Thread(target=_try_dispatch, daemon=True)
                t.start()
                t.join(timeout=15.0)
                if t.is_alive() or "error" in dispatch_box or "stream" not in dispatch_box:
                    new_pids = _list_corel_pids() - pre_pids
                    if new_pids:
                        _kill_pids(new_pids)
                    exc = dispatch_box.get("error")
                    if t.is_alive():
                        raise RuntimeError(
                            "CorelDRAW COM timed out starting in the background (15s). "
                            "Your CorelDRAW installation may be waiting on its welcome/sign-in screen or have COM automation disabled. "
                            "Tip: Open CorelDRAW into a workspace first and retry, or export to SVG (Vector) which CorelDRAW opens directly with editable vectors, fonts, and colors."
                        )
                    err_str = str(exc)
                    if "-2146959355" in err_str or "Server execution failed" in err_str:
                        raise RuntimeError(
                            "CorelDRAW COM could not start automatically (-2146959355: Server execution failed). "
                            "Your CorelDRAW installation may be waiting on sign-in/welcome screen or have VBA/COM automation disabled. "
                            "Tip: Open CorelDRAW first and retry, or export to SVG (Vector) which CorelDRAW opens with editable vectors, fonts, and colors."
                        ) from exc  # type: ignore[arg-type]
                    raise RuntimeError(f"CorelDRAW COM launch failed: {exc}")

                unk = pythoncom.CoGetInterfaceAndReleaseStream(dispatch_box["stream"], pythoncom.IID_IDispatch)  # type: ignore[arg-type]
                app = win32com.client.Dispatch(unk)
                launched_new = True

            try:
                app.Visible = False
            except Exception:
                pass
            try:
                app.EventsEnabled = False
            except Exception:
                pass
            try:
                app.Optimization = True
            except Exception:
                pass

            try:
                doc = app.OpenDocument(str(input_path.resolve()))
            except Exception:
                if input_path.suffix.lower() == ".pdf":
                    doc = app.CreateDocument()
                    doc.ActiveLayer.Import(str(input_path.resolve()))
                else:
                    raise

            if target_ext == "pdf":
                doc.PublishToPDF(str(output_path.resolve()))
            elif target_ext in ("cdr", "cdt", "cmx"):
                doc.SaveAs(str(output_path.resolve()))
            else:
                raise ValueError(f"Unsupported CorelDRAW COM target format: {target_ext}")
        finally:
            if doc is not None:
                try:
                    doc.Close()
                except Exception:
                    pass
                doc = None
            if app is not None:
                try:
                    app.EventsEnabled = True
                except Exception:
                    pass
                try:
                    app.Optimization = False
                except Exception:
                    pass
                if launched_new:
                    try:
                        app.Quit()
                    except Exception:
                        pass
                app = None
            pythoncom.CoUninitialize()


def excel_to_pdf_com(input_path: Path, pdf_path: Path) -> None:
    import pythoncom
    import win32com.client

    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    if pdf_path.exists():
        pdf_path.unlink()

    with _COM_LOCK:
        pythoncom.CoInitialize()
        app = None
        wb = None
        try:
            app = win32com.client.DispatchEx("Excel.Application")
            app.Visible = False
            app.DisplayAlerts = False
            wb = app.Workbooks.Open(str(input_path.resolve()), ReadOnly=True)
            # 0 = xlTypePDF
            wb.ExportAsFixedFormat(0, str(pdf_path.resolve()))
        finally:
            if wb is not None:
                try:
                    wb.Close(SaveChanges=False)
                except Exception:
                    pass
                wb = None
            if app is not None:
                try:
                    app.Quit()
                except Exception:
                    pass
                app = None
            pythoncom.CoUninitialize()


def check_word_com_available() -> bool:
    try:
        import win32com.client
        import pythoncom
        with _COM_LOCK:
            pythoncom.CoInitialize()
            try:
                word = win32com.client.DispatchEx("Word.Application")
                word.Quit(SaveChanges=False)
                return True
            finally:
                pythoncom.CoUninitialize()
    except Exception:
        return False


def get_engine_status() -> Dict[str, bool]:
    engines = {
        "pymupdf": False,
        "chrome_headless": find_chrome_exe() is not None,
        "word_com": _is_word_com_installed(),
        "powerpoint_com": _is_com_progid_installed("PowerPoint.Application"),
        "coreldraw_com": _is_com_progid_installed("CorelDRAW.Application"),
        "coreldraw_exe": find_coreldraw_exe() is not None,
        "rapidocr": False,
        "pdf2docx": False,
        "psd_tools": False,
        "libreoffice": find_libreoffice_exe() is not None,
    }
    try:
        import fitz  # noqa: F401
        engines["pymupdf"] = True
    except Exception:
        pass
    try:
        import pdf2docx  # noqa: F401
        engines["pdf2docx"] = True
    except Exception:
        pass
    try:
        import rapidocr_onnxruntime  # noqa: F401
        engines["rapidocr"] = True
    except Exception:
        pass
    try:
        import psd_tools  # noqa: F401
        import pytoshop  # noqa: F401
        engines["psd_tools"] = True
    except Exception:
        pass
    return engines
