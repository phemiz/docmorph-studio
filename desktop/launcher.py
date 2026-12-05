from __future__ import annotations

import multiprocessing
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path


def _setup_stdio_logging() -> None:
    """Redirect None stdout/stderr in PyInstaller --windowed builds to a local log file."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    local_app_data = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    log_dir = local_app_data / "DocMorphStudio" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = open(log_dir / "desktop.log", "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log_file  # type: ignore[assignment]
    if sys.stderr is None:
        sys.stderr = log_file  # type: ignore[assignment]


def _ensure_backend_on_path() -> None:
    if not getattr(sys, "frozen", False):
        repo_root = Path(__file__).resolve().parent.parent
        backend_dir = repo_root / "backend"
        if str(backend_dir) not in sys.path:
            sys.path.insert(0, str(backend_dir))


def _pick_free_port(host: str = "127.0.0.1") -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def _wait_for_server(url: str, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


def _resolve_icon_path() -> str | None:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidate = Path(sys._MEIPASS) / "assets" / "icon.ico"  # type: ignore[attr-defined]
    else:
        candidate = Path(__file__).resolve().parent / "assets" / "icon.ico"
    return str(candidate) if candidate.is_file() else None


def _resolve_webview_storage() -> str:
    local_app_data = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    storage = local_app_data / "DocMorphStudio" / "webview"
    storage.mkdir(parents=True, exist_ok=True)
    return str(storage)


def main() -> None:
    multiprocessing.freeze_support()
    _setup_stdio_logging()
    _ensure_backend_on_path()

    import uvicorn
    from app.main import app as fastapi_app

    host = "127.0.0.1"
    port = _pick_free_port(host)
    base_url = f"http://{host}:{port}"

    config = uvicorn.Config(
        fastapi_app,
        host=host,
        port=port,
        log_config=None,
        access_log=False,
    )
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    _wait_for_server(f"{base_url}/api/health", timeout=20.0)

    # Headless smoke-test hook for automated verification of the compiled EXE
    if "--headless-check" in sys.argv:
        try:
            with urllib.request.urlopen(f"{base_url}/api/health", timeout=5.0) as r:
                health_body = r.read().decode("utf-8", errors="ignore")
            with urllib.request.urlopen(f"{base_url}/", timeout=5.0) as r2:
                index_status = r2.status
            print(f"HEADLESS_CHECK_OK port={port} index_status={index_status} health={health_body}")
        finally:
            server.should_exit = True
            server_thread.join(timeout=3.0)
        return

    try:
        import webview

        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True

        webview.create_window(
            title="DocMorph Studio",
            url=base_url,
            width=1360,
            height=860,
            min_size=(1024, 680),
            resizable=True,
            text_select=True,
        )
        webview.start(
            private_mode=False,
            storage_path=_resolve_webview_storage(),
            icon=_resolve_icon_path(),
        )
    except Exception as exc:
        print(f"PyWebView unavailable ({exc}); opening in default browser at {base_url}")
        webbrowser.open(base_url)
        try:
            while server_thread.is_alive():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
    finally:
        server.should_exit = True
        server_thread.join(timeout=3.0)


if __name__ == "__main__":
    main()
