from __future__ import annotations
import json
import shutil
import threading
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.config import (
    ALL_OUTPUT_FORMATS,
    FORMAT_MATRIX,
    HISTORY_FILE,
    IMAGE_INPUT_FORMATS,
    OUTPUTS_DIR,
    PREVIEWS_DIR,
    SUPPORTED_INPUT_FORMATS,
    TEMP_DIR,
    UPLOADS_DIR,
)
from app.converters.fidelity import compute_visual_fidelity, render_converted_previews
from app.converters.forward import _slice_pdf_pages, convert_to_pdf
from app.converters.inspector import (
    get_cached_bridge_pdf,
    inspect_document,
    render_single_pdf_page_preview,
    set_cached_bridge_pdf,
)
from app.converters.open_in_export import prepare_open_in_export, render_single_svg_page_preview
from app.converters.reverse import convert_doc_to_doc, convert_pdf_to_doc
from app.models import (
    BatchConvertRequest,
    BatchConvertResponse,
    BatchStatusResponse,
    ConversionOptions,
    ConvertRequest,
    ConvertResponse,
    InspectResponse,
    JobStatusResponse,
)
from app.utils.fonts import get_system_font_list
from app.utils.office import (
    get_engine_status,
    get_offline_app_info,
    get_online_target,
    get_open_targets_for_ext,
    launch_offline_app,
    open_in_coreldraw,
)

router = APIRouter(prefix="/api")

_STATE_LOCK = threading.Lock()
_UPLOADS: Dict[str, Dict[str, Any]] = {}
_JOBS: Dict[str, Dict[str, Any]] = {}
_BATCHES: Dict[str, List[str]] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_history() -> List[Dict[str, Any]]:
    if not HISTORY_FILE.exists():
        return []
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_history(items: List[Dict[str, Any]]) -> None:
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_FILE.write_text(json.dumps(items, indent=2), encoding="utf-8")


def _append_history(job_record: Dict[str, Any]) -> None:
    with _STATE_LOCK:
        items = _load_history()
        items = [it for it in items if it.get("job_id") != job_record.get("job_id")]
        items.insert(0, {
            "job_id": job_record["job_id"],
            "file_id": job_record["file_id"],
            "source_filename": job_record["source_filename"],
            "source_ext": job_record["source_ext"],
            "target_format": job_record["target_format"],
            "mode": job_record["mode"],
            "status": job_record["status"],
            "fidelity_score": job_record.get("fidelity_score"),
            "elapsed_ms": job_record.get("elapsed_ms"),
            "output_filename": job_record.get("output_filename"),
            "download_url": job_record.get("download_url"),
            "warnings": job_record.get("warnings", []),
            "created_at": job_record.get("created_at", _now_iso()),
        })
        _save_history(items[:200])


def _find_uploaded_file(file_id: str) -> Dict[str, Any]:
    with _STATE_LOCK:
        meta = _UPLOADS.get(file_id)
    if meta and Path(meta["path"]).exists():
        return meta
    # Fallback scan on disk in case server restarted
    for p in UPLOADS_DIR.glob(f"{file_id}_*"):
        if p.is_file():
            orig_name = p.name[len(file_id) + 1:]
            ext = p.suffix.lower().lstrip(".")
            orig_previews = [
                f"/api/files/{file_id}/preview/original/{i}"
                for i in range(1, len(list((PREVIEWS_DIR / file_id / "original").glob("page_*.png"))) + 1)
            ]
            return {
                "file_id": file_id,
                "path": str(p),
                "filename": orig_name,
                "ext": ext,
                "preview_pages": orig_previews,
            }
    raise HTTPException(status_code=404, detail=f"Uploaded file '{file_id}' not found.")


def _update_job(job_id: str, **kwargs) -> None:
    with _STATE_LOCK:
        if job_id in _JOBS:
            _JOBS[job_id].update(kwargs)


def _run_conversion_job(job_id: str, req: ConvertRequest) -> None:
    t_start = time.perf_counter()
    warnings: List[str] = []
    try:
        meta = _find_uploaded_file(req.file_id)
        src_path = Path(meta["path"])
        src_ext = meta["ext"].lower().lstrip(".")
        target = req.target_format.lower().lstrip(".")
        orig_stem = Path(meta["filename"]).stem
        out_filename = f"{orig_stem}.{target}"
        out_path = OUTPUTS_DIR / f"{job_id}_{out_filename}"

        _update_job(
            job_id,
            status="processing",
            stage="parsing",
            progress=15,
            message=f"Parsing {meta['filename']}...",
        )

        # Stage 2: extracting styles
        _update_job(
            job_id,
            stage="extracting_styles",
            progress=35,
            message="Extracting fonts, color swatches, and layout structure...",
        )

        # Stage 3: reconstructing target format
        _update_job(
            job_id,
            stage="reconstructing",
            progress=60,
            message=f"Reconstructing {target.upper()} ({req.mode} profile)...",
        )

        cached_bridge = (
            get_cached_bridge_pdf(req.file_id)
            if (src_ext != "pdf" and not req.options.font_overrides)
            else None
        )
        office_bridge_exts = {"docx", "doc", "odt", "rtf", "html", "htm", "pptx", "ppt", "ppsx", "odp", "xlsx"}
        direct_word_pair = src_ext in {"docx", "doc", "rtf", "odt", "html", "htm"} and target in {"docx", "doc", "rtf", "odt", "html", "txt"}
        direct_ppt_pair = src_ext in {"ppt", "pptx", "ppsx", "pps", "potx", "pptm", "odp"} and target in {"pptx", "ppt", "ppsx", "potx", "odp"}

        if target == "pdf":
            if (
                cached_bridge is not None
                and src_ext in office_bridge_exts
                and not req.options.color_overrides
                and not req.options.text_replacements
            ):
                out_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(cached_bridge), str(out_path))
                _slice_pdf_pages(out_path, req.options.page_range)
            else:
                convert_to_pdf(src_path, out_path, options=req.options, warnings=warnings)
        elif src_ext == "pdf":
            convert_pdf_to_doc(
                src_path,
                out_path,
                target_format=target,
                mode=req.mode,
                options=req.options,
                warnings=warnings,
            )
        elif (
            cached_bridge is not None
            and src_ext in office_bridge_exts
            and src_ext not in IMAGE_INPUT_FORMATS
            and not direct_word_pair
            and not direct_ppt_pair
        ):
            convert_pdf_to_doc(
                cached_bridge,
                out_path,
                target_format=target,
                mode=req.mode,
                options=req.options,
                warnings=warnings,
            )
        else:
            convert_doc_to_doc(
                src_path,
                out_path,
                target_format=target,
                mode=req.mode,
                options=req.options,
                warnings=warnings,
            )

        if not out_path.exists() or out_path.stat().st_size == 0:
            raise RuntimeError(f"Conversion produced an empty or missing file for .{target}")

        # Stage 4: verifying visual fidelity & generating converted previews
        _update_job(
            job_id,
            stage="verifying",
            progress=85,
            message="Rendering previews and verifying visual fidelity...",
        )

        converted_previews = render_converted_previews(
            out_path,
            preview_id=job_id,
            file_id=req.file_id,
            dpi=144,
        )
        fidelity_score = compute_visual_fidelity(
            src_path,
            out_path,
            file_id=req.file_id,
            preview_id=job_id,
        )

        elapsed_ms = int((time.perf_counter() - t_start) * 1000)
        original_previews = meta.get("preview_pages", [])
        if not original_previews:
            orig_dir = PREVIEWS_DIR / req.file_id / "original"
            n_orig = len(list(orig_dir.glob("page_*.png")))
            original_previews = [f"/api/files/{req.file_id}/preview/original/{i}" for i in range(1, n_orig + 1)]

        _update_job(
            job_id,
            status="done",
            stage="done",
            progress=100,
            message="Conversion complete",
            fidelity_score=fidelity_score,
            elapsed_ms=elapsed_ms,
            original_previews=original_previews,
            converted_previews=converted_previews,
            download_url=f"/api/jobs/{job_id}/download",
            output_filename=out_filename,
            output_path=str(out_path),
            warnings=warnings,
            error=None,
        )
        with _STATE_LOCK:
            snapshot = dict(_JOBS[job_id])
        _append_history(snapshot)

    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t_start) * 1000)
        _update_job(
            job_id,
            status="error",
            stage="error",
            progress=100,
            message=str(exc),
            elapsed_ms=elapsed_ms,
            warnings=warnings,
            error=str(exc),
        )
        with _STATE_LOCK:
            snapshot = dict(_JOBS[job_id])
        _append_history(snapshot)


@router.get("/health")
def health_check() -> Dict[str, Any]:
    return {
        "status": "ok",
        "engines": get_engine_status(),
        "version": "1.0.0",
    }


@router.get("/formats")
def get_formats() -> Dict[str, Any]:
    return {
        "inputs": SUPPORTED_INPUT_FORMATS,
        "outputs": ALL_OUTPUT_FORMATS,
        "matrix": FORMAT_MATRIX,
    }


@router.get("/system-fonts")
def get_system_fonts() -> Dict[str, List[str]]:
    return {"fonts": get_system_font_list()}


@router.post("/inspect", response_model=InspectResponse)
async def inspect_uploaded_file(file: UploadFile = File(...)) -> InspectResponse:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename.")
    safe_name = Path(file.filename).name
    ext = Path(safe_name).suffix.lower().lstrip(".")
    if ext not in SUPPORTED_INPUT_FORMATS:
        raise HTTPException(status_code=400, detail=f"Unsupported file extension: .{ext}")

    file_id = uuid.uuid4().hex[:12]
    dest_path = UPLOADS_DIR / f"{file_id}_{safe_name}"
    content = await file.read()
    dest_path.write_bytes(content)

    result = inspect_document(dest_path, file_id=file_id, original_filename=safe_name)
    with _STATE_LOCK:
        _UPLOADS[file_id] = {
            "file_id": file_id,
            "path": str(dest_path),
            "filename": safe_name,
            "ext": ext,
            "preview_pages": result.preview_pages,
        }
    return result


def _create_job_record(req: ConvertRequest) -> str:
    meta = _find_uploaded_file(req.file_id)
    target = req.target_format.lower().lstrip(".")
    if target not in ALL_OUTPUT_FORMATS:
        raise HTTPException(status_code=400, detail=f"Unsupported target format: .{target}")
    job_id = uuid.uuid4().hex[:12]
    with _STATE_LOCK:
        _JOBS[job_id] = {
            "job_id": job_id,
            "file_id": req.file_id,
            "source_filename": meta["filename"],
            "source_path": meta.get("path", ""),
            "source_ext": meta["ext"],
            "target_format": target,
            "mode": req.mode,
            "options": req.options.model_dump(),
            "status": "queued",
            "stage": "parsing",
            "progress": 5,
            "message": "Queued for conversion...",
            "fidelity_score": None,
            "elapsed_ms": None,
            "original_previews": meta.get("preview_pages", []),
            "converted_previews": [],
            "download_url": None,
            "output_filename": None,
            "output_path": None,
            "warnings": [],
            "error": None,
            "created_at": _now_iso(),
        }
    return job_id


@router.post("/convert", response_model=ConvertResponse)
async def convert_document(req: ConvertRequest, background_tasks: BackgroundTasks) -> ConvertResponse:
    job_id = _create_job_record(req)
    background_tasks.add_task(_run_conversion_job, job_id, req)
    return ConvertResponse(job_id=job_id, status="queued")


def _job_to_response(raw: Dict[str, Any]) -> JobStatusResponse:
    return JobStatusResponse(
        job_id=raw["job_id"],
        file_id=raw.get("file_id", ""),
        source_filename=raw.get("source_filename", ""),
        source_ext=raw.get("source_ext", ""),
        target_format=raw.get("target_format", ""),
        mode=raw.get("mode", "exact"),
        status=raw["status"],
        stage=raw["stage"],
        progress=raw["progress"],
        message=raw.get("message", ""),
        fidelity_score=raw.get("fidelity_score"),
        elapsed_ms=raw.get("elapsed_ms"),
        original_previews=raw.get("original_previews", []),
        converted_previews=raw.get("converted_previews", []),
        download_url=raw.get("download_url"),
        output_filename=raw.get("output_filename"),
        warnings=raw.get("warnings", []),
        error=raw.get("error"),
        created_at=raw.get("created_at", ""),
    )


@router.get("/jobs/{job_id}", response_model=JobStatusResponse)
def get_job_status(job_id: str) -> JobStatusResponse:
    with _STATE_LOCK:
        job = _JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    return _job_to_response(job)


@router.get("/jobs/{job_id}/download")
def download_job_output(job_id: str):
    with _STATE_LOCK:
        job = _JOBS.get(job_id)
    out_path: Optional[Path] = None
    out_name: Optional[str] = None
    if job and job.get("output_path"):
        out_path = Path(job["output_path"])
        out_name = job.get("output_filename") or out_path.name
    else:
        # Fallback: look up on disk (e.g. from history after restart)
        matches = list(OUTPUTS_DIR.glob(f"{job_id}_*"))
        if matches:
            out_path = matches[0]
            out_name = out_path.name[len(job_id) + 1:]

    if not out_path or not out_path.exists():
        raise HTTPException(status_code=404, detail="Converted file not ready or not found.")

    return FileResponse(
        path=str(out_path),
        filename=out_name,
        media_type="application/octet-stream",
    )


@router.post("/batch/convert", response_model=BatchConvertResponse)
async def batch_convert(req: BatchConvertRequest, background_tasks: BackgroundTasks) -> BatchConvertResponse:
    if not req.items:
        raise HTTPException(status_code=400, detail="Batch items cannot be empty.")
    batch_id = uuid.uuid4().hex[:12]
    job_ids: List[str] = []
    for item in req.items:
        jid = _create_job_record(item)
        job_ids.append(jid)
        background_tasks.add_task(_run_conversion_job, jid, item)
    with _STATE_LOCK:
        _BATCHES[batch_id] = job_ids
    return BatchConvertResponse(batch_id=batch_id, job_ids=job_ids)


@router.get("/batch/{batch_id}", response_model=BatchStatusResponse)
def get_batch_status(batch_id: str) -> BatchStatusResponse:
    with _STATE_LOCK:
        job_ids = _BATCHES.get(batch_id)
    if job_ids is None:
        raise HTTPException(status_code=404, detail=f"Batch '{batch_id}' not found.")
    with _STATE_LOCK:
        jobs = [_job_to_response(_JOBS[jid]) for jid in job_ids if jid in _JOBS]
    if all(j.status == "done" for j in jobs):
        b_status = "done"
    elif any(j.status == "error" for j in jobs) and all(j.status in ("done", "error") for j in jobs):
        b_status = "partial_error" if any(j.status == "done" for j in jobs) else "error"
    else:
        b_status = "processing"
    return BatchStatusResponse(batch_id=batch_id, status=b_status, jobs=jobs)


@router.get("/batch/{batch_id}/download")
def download_batch_zip(batch_id: str):
    with _STATE_LOCK:
        job_ids = _BATCHES.get(batch_id)
    if job_ids is None:
        raise HTTPException(status_code=404, detail=f"Batch '{batch_id}' not found.")

    zip_path = TEMP_DIR / f"batch_{batch_id}.zip"
    added = 0
    seen_names: Dict[str, int] = {}
    with zipfile.ZipFile(str(zip_path), "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for jid in job_ids:
            with _STATE_LOCK:
                job = _JOBS.get(jid)
            if not job or job.get("status") != "done" or not job.get("output_path"):
                continue
            p = Path(job["output_path"])
            if not p.exists():
                continue
            arcname = job.get("output_filename") or p.name
            if arcname in seen_names:
                seen_names[arcname] += 1
                stem = Path(arcname).stem
                suf = Path(arcname).suffix
                arcname = f"{stem}_{seen_names[arcname]}{suf}"
            else:
                seen_names[arcname] = 1
            zf.write(str(p), arcname=arcname)
            added += 1

    if added == 0:
        raise HTTPException(status_code=400, detail="No completed files in batch to archive.")

    return FileResponse(
        path=str(zip_path),
        filename=f"docmorph_batch_{batch_id}.zip",
        media_type="application/zip",
    )


@router.get("/history")
def get_history() -> Dict[str, Any]:
    with _STATE_LOCK:
        items = _load_history()
    return {"items": items}


@router.delete("/history/{job_id}")
def delete_history_item(job_id: str) -> Dict[str, Any]:
    with _STATE_LOCK:
        items = _load_history()
        new_items = [it for it in items if it.get("job_id") != job_id]
        if len(new_items) == len(items):
            raise HTTPException(status_code=404, detail=f"History item '{job_id}' not found.")
        _save_history(new_items)
        _JOBS.pop(job_id, None)
    # Clean up output file & job previews if present
    for f in OUTPUTS_DIR.glob(f"{job_id}_*"):
        try:
            f.unlink()
        except Exception:
            pass
    prev_dir = PREVIEWS_DIR / job_id
    if prev_dir.exists():
        shutil.rmtree(prev_dir, ignore_errors=True)
    return {"deleted": True, "job_id": job_id}


class OpenInRequest(BaseModel):
    app_id: str
    force_system_default: bool = False
    page_range: Optional[str] = None


class ExtractPagesRequest(BaseModel):
    page_range: str = ""


def _resolve_job_output_file(job_id: str) -> tuple[Path, str, Optional[Path], ConversionOptions, Optional[str]]:
    with _STATE_LOCK:
        job = _JOBS.get(job_id)
    out_path = Path(job["output_path"]) if job and job.get("output_path") else None
    out_name = job.get("output_filename") if job else None
    job_file_id: Optional[str] = job.get("file_id") if job else None
    src_path: Optional[Path] = None
    if job and job.get("source_path") and Path(job["source_path"]).exists():
        src_path = Path(job["source_path"])
    elif job_file_id:
        try:
            src_path = Path(_find_uploaded_file(job_file_id)["path"])
        except Exception:
            src_path = None
    opts = ConversionOptions(**job["options"]) if (job and isinstance(job.get("options"), dict)) else ConversionOptions()
    if not out_path or not out_path.exists():
        matches = list(OUTPUTS_DIR.glob(f"{job_id}_*"))
        if matches:
            out_path = matches[0]
            out_name = out_path.name[len(job_id) + 1 :]
    if not out_path or not out_path.exists():
        raise HTTPException(status_code=404, detail="Converted output file not found.")
    return out_path, (out_name or out_path.name), src_path, opts, job_file_id


@router.get("/jobs/{job_id}/open-targets")
def get_job_open_targets(job_id: str) -> Dict[str, Any]:
    out_path, out_name, _, _, _ = _resolve_job_output_file(job_id)
    ext = Path(out_name or out_path.name).suffix.lower().lstrip(".")
    return {
        "ext": ext,
        "targets": get_open_targets_for_ext(ext),
    }


@router.get("/jobs/{job_id}/open-in-download")
def download_open_in_artifact(job_id: str, file: str):
    safe_name = Path(file).name
    target = (TEMP_DIR / "open" / job_id / safe_name).resolve()
    base_dir = (TEMP_DIR / "open" / job_id).resolve()
    if base_dir not in target.parents or not target.exists():
        raise HTTPException(status_code=404, detail="Prepared export file not found.")
    return FileResponse(path=str(target), filename=safe_name, media_type="application/octet-stream")


@router.post("/jobs/{job_id}/open-in")
def open_job_in_app(job_id: str, req: OpenInRequest) -> Dict[str, Any]:
    out_path, out_name, src_path, opts, job_file_id = _resolve_job_output_file(job_id)
    if req.page_range is not None:
        opts = opts.model_copy(update={"page_range": req.page_range.strip()})
    app_id = (req.app_id or "").strip().lower()
    if not app_id:
        raise HTTPException(status_code=400, detail="Missing 'app_id'.")

    online = get_online_target(app_id)
    if online is not None:
        downloads_dir = Path.home() / "Downloads"
        downloads_dir.mkdir(parents=True, exist_ok=True)
        # Prepare inside clean job temp folder first, then place non-colliding copy in Downloads
        clean_dir = TEMP_DIR / "open" / job_id
        _, _, dl_src, export_ext, page_count = prepare_open_in_export(
            src_path=src_path,
            out_path=out_path,
            orig_filename=out_name,
            app_id=app_id,
            dest_dir=clean_dir,
            options=opts,
            file_id=job_file_id,
        )
        dest = downloads_dir / dl_src.name
        if dest.exists():
            stem = dl_src.stem
            suffix = dl_src.suffix
            counter = 1
            while dest.exists():
                dest = downloads_dir / f"{stem} ({counter}){suffix}"
                counter += 1
        shutil.copy2(str(dl_src), str(dest))
        page_word = "page" if page_count == 1 else "pages"
        return {
            "launched": True,
            "not_installed": False,
            "mode": "online",
            "app_name": online["name"],
            "url": online["url"],
            "saved_path": str(dest),
            "download_url": f"/api/jobs/{job_id}/open-in-download?file={dl_src.name}",
            "export_ext": export_ext,
            "page_count": page_count,
            "message": f"Saved {page_count}-{page_word} '{dest.name}' to Downloads. Drag and drop or upload it into {online['name']}.",
        }

    # Validate offline app_id before running export conversion
    try:
        display_name, exe = get_offline_app_info(app_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    clean_dir = TEMP_DIR / "open" / job_id
    launch_primary, all_files, dl_artifact, export_ext, page_count = prepare_open_in_export(
        src_path=src_path,
        out_path=out_path,
        orig_filename=out_name,
        app_id=app_id,
        dest_dir=clean_dir,
        options=opts,
        file_id=job_file_id,
    )
    download_url = f"/api/jobs/{job_id}/open-in-download?file={dl_artifact.name}"
    page_word = "page" if page_count == 1 else "pages"

    if req.force_system_default:
        try:
            launch_offline_app(launch_primary, "system_default")
            return {
                "launched": True,
                "not_installed": False,
                "mode": "offline",
                "app_name": "Default Windows App",
                "url": None,
                "saved_path": str(launch_primary),
                "download_url": download_url,
                "export_ext": export_ext,
                "page_count": page_count,
                "message": f"Opened {page_count}-{page_word} '{dl_artifact.name}' using Default Windows App.",
            }
        except Exception as exc:
            return {
                "launched": False,
                "not_installed": False,
                "launch_failed": True,
                "mode": "offline",
                "app_name": "Default Windows App",
                "url": None,
                "saved_path": str(launch_primary),
                "download_url": download_url,
                "export_ext": export_ext,
                "page_count": page_count,
                "message": str(exc),
            }

    if exe is None:
        return {
            "launched": False,
            "not_installed": True,
            "mode": "offline",
            "app_name": display_name,
            "url": None,
            "saved_path": str(launch_primary),
            "download_url": download_url,
            "export_ext": export_ext,
            "page_count": page_count,
            "message": f"{display_name} was not detected on this device. Your {page_count}-{page_word} .{export_ext.upper()} export is ready to download or open with your default app.",
        }

    try:
        app_name = launch_offline_app(all_files if app_id == "paintnet" else launch_primary, app_id)
    except Exception as exc:
        return {
            "launched": False,
            "not_installed": False,
            "launch_failed": True,
            "mode": "offline",
            "app_name": display_name,
            "url": None,
            "saved_path": str(launch_primary),
            "download_url": download_url,
            "export_ext": export_ext,
            "page_count": page_count,
            "message": f"Prepared {page_count}-{page_word} '{dl_artifact.name}', but {display_name} failed to launch ({exc}).",
        }
    extra_hint = ""
    if app_id == "coreldraw" and page_count > 1:
        extra_hint = " Choose 'All Pages' in CorelDRAW's Import PDF dialog to edit each page on its own tab."
    return {
        "launched": True,
        "not_installed": False,
        "mode": "offline",
        "app_name": app_name,
        "url": None,
        "saved_path": str(launch_primary),
        "download_url": download_url,
        "export_ext": export_ext,
        "page_count": page_count,
        "message": f"Launched {page_count}-{page_word} '{dl_artifact.name}' in {app_name}.{extra_hint}",
    }


@router.post("/jobs/{job_id}/open-in-coreldraw")
def open_job_in_coreldraw(job_id: str) -> Dict[str, Any]:
    out_path, out_name, src_path, opts, job_file_id = _resolve_job_output_file(job_id)
    clean_dir = TEMP_DIR / "open" / job_id
    launch_primary, _, _, _, page_count = prepare_open_in_export(
        src_path=src_path,
        out_path=out_path,
        orig_filename=out_name,
        app_id="coreldraw",
        dest_dir=clean_dir,
        options=opts,
        file_id=job_file_id,
    )
    try:
        open_in_coreldraw(launch_primary)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"launched": True, "path": str(launch_primary), "page_count": page_count}


@router.post("/files/{file_id}/extract-pages")
def extract_pages_pdf(file_id: str, req: ExtractPagesRequest):
    from app.converters.open_in_export import _ensure_pdf14_mediabox_cropbox
    meta = _find_uploaded_file(file_id)
    src_path = Path(meta["path"])
    src_ext = meta["ext"].lower().lstrip(".")
    stem = Path(meta["filename"]).stem

    out_dir = TEMP_DIR / "extract" / file_id
    out_dir.mkdir(parents=True, exist_ok=True)
    bridge_pdf = out_dir / f"{stem}_bridge.pdf"
    if src_ext == "pdf":
        bridge_pdf = src_path
    else:
        cached = get_cached_bridge_pdf(file_id)
        if cached is not None:
            bridge_pdf = cached
        else:
            convert_to_pdf(src_path, bridge_pdf, options=ConversionOptions(preserve_background=True))
            set_cached_bridge_pdf(file_id, bridge_pdf, move=False)

    final_pdf = out_dir / f"{stem}_extracted.pdf"
    _ensure_pdf14_mediabox_cropbox(bridge_pdf, final_pdf, page_range=req.page_range)
    return FileResponse(path=str(final_pdf), filename=f"{stem}_pages.pdf", media_type="application/pdf")


@router.get("/files/{file_id}/preview/{kind}/{page}")
def get_preview_image(file_id: str, kind: str, page: int):
    if kind not in ("original", "converted"):
        raise HTTPException(status_code=400, detail="Preview kind must be 'original' or 'converted'.")
    if page < 1:
        raise HTTPException(status_code=400, detail="Page must be >= 1.")
    img_path = PREVIEWS_DIR / file_id / kind / f"page_{page}.png"
    if img_path.exists() and img_path.stat().st_size > 0:
        return FileResponse(path=str(img_path), media_type="image/png")

    # Lazy on-demand rendering for pages beyond the initial eager preview batch
    rendered: Optional[Path] = None
    try:
        if kind == "original":
            meta = _find_uploaded_file(file_id)
            src_path = Path(meta["path"])
            src_ext = meta["ext"].lower().lstrip(".")
            if src_ext == "pdf":
                rendered = render_single_pdf_page_preview(src_path, file_id, "original", page, dpi=120)
            else:
                bridge = get_cached_bridge_pdf(file_id)
                if bridge is None:
                    tmp_pdf = TEMP_DIR / f"lazy_orig_{file_id}.pdf"
                    convert_to_pdf(src_path, tmp_pdf, options=ConversionOptions(preserve_background=True))
                    bridge = set_cached_bridge_pdf(file_id, tmp_pdf, move=True) or tmp_pdf
                rendered = render_single_pdf_page_preview(bridge, file_id, "original", page, dpi=120)
        else:
            out_path, _, _, _, _ = _resolve_job_output_file(file_id)
            out_ext = out_path.suffix.lower().lstrip(".")
            if out_ext == "svg":
                rendered = render_single_svg_page_preview(out_path, file_id, "converted", page, dpi=120)
            elif out_ext == "pdf":
                rendered = render_single_pdf_page_preview(out_path, file_id, "converted", page, dpi=120)
            else:
                bridge = get_cached_bridge_pdf(f"job_{file_id}")
                if bridge is None:
                    tmp_pdf = TEMP_DIR / f"lazy_conv_{file_id}.pdf"
                    convert_to_pdf(out_path, tmp_pdf, options=ConversionOptions(preserve_background=True, theme="paper"))
                    bridge = set_cached_bridge_pdf(f"job_{file_id}", tmp_pdf, move=True) or tmp_pdf
                rendered = render_single_pdf_page_preview(bridge, file_id, "converted", page, dpi=120)
    except HTTPException:
        raise
    except Exception:
        rendered = None

    if rendered and rendered.exists():
        return FileResponse(path=str(rendered), media_type="image/png")
    raise HTTPException(status_code=404, detail=f"Preview page {page} not found.")
