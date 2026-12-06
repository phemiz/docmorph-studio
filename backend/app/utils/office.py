from __future__ import annotations
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Dict, Optional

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
