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
    OUTPUTS_DIR,
    PREVIEWS_DIR,
    SUPPORTED_INPUT_FORMATS,
    TEMP_DIR,
    UPLOADS_DIR,
)
from app.converters.fidelity import compute_visual_fidelity, render_converted_previews
from app.converters.forward import convert_to_pdf
from app.converters.inspector import inspect_document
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

        if target == "pdf":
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
            "source_ext": meta["ext"],
            "target_format": target,
            "mode": req.mode,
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


def _resolve_job_output_file(job_id: str) -> tuple[Path, str]:
    with _STATE_LOCK:
        job = _JOBS.get(job_id)
    out_path = Path(job["output_path"]) if job and job.get("output_path") else None
    out_name = job.get("output_filename") if job else None
    if not out_path or not out_path.exists():
        matches = list(OUTPUTS_DIR.glob(f"{job_id}_*"))
        if matches:
            out_path = matches[0]
            out_name = out_path.name[len(job_id) + 1 :]
    if not out_path or not out_path.exists():
        raise HTTPException(status_code=404, detail="Converted output file not found.")
    return out_path, (out_name or out_path.name)


@router.get("/jobs/{job_id}/open-targets")
def get_job_open_targets(job_id: str) -> Dict[str, Any]:
    out_path, out_name = _resolve_job_output_file(job_id)
    ext = Path(out_name or out_path.name).suffix.lower().lstrip(".")
    return {
        "ext": ext,
        "targets": get_open_targets_for_ext(ext),
    }


@router.post("/jobs/{job_id}/open-in")
def open_job_in_app(job_id: str, req: OpenInRequest) -> Dict[str, Any]:
    out_path, out_name = _resolve_job_output_file(job_id)
    app_id = (req.app_id or "").strip().lower()
    if not app_id:
        raise HTTPException(status_code=400, detail="Missing 'app_id'.")

    online = get_online_target(app_id)
    if online is not None:
        downloads_dir = Path.home() / "Downloads"
        downloads_dir.mkdir(parents=True, exist_ok=True)
        dest = downloads_dir / out_name
        if dest.exists():
            stem = Path(out_name).stem
            suffix = Path(out_name).suffix
            counter = 1
            while dest.exists():
                dest = downloads_dir / f"{stem} ({counter}){suffix}"
                counter += 1
        shutil.copy2(str(out_path), str(dest))
        return {
            "launched": True,
            "mode": "online",
            "url": online["url"],
            "saved_path": str(dest),
            "message": f"Saved '{dest.name}' to Downloads. Drag and drop or open it in {online['name']}.",
        }

    clean_dir = TEMP_DIR / "open" / job_id
    clean_dir.mkdir(parents=True, exist_ok=True)
    clean_file = clean_dir / out_name
    shutil.copy2(str(out_path), str(clean_file))
    try:
        app_name = launch_offline_app(clean_file, app_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "launched": True,
        "mode": "offline",
        "url": None,
        "saved_path": str(clean_file),
        "message": f"Launched '{out_name}' in {app_name}.",
    }


@router.post("/jobs/{job_id}/open-in-coreldraw")
def open_job_in_coreldraw(job_id: str) -> Dict[str, Any]:
    out_path, out_name = _resolve_job_output_file(job_id)
    clean_dir = TEMP_DIR / "open" / job_id
    clean_dir.mkdir(parents=True, exist_ok=True)
    clean_file = clean_dir / out_name
    shutil.copy2(str(out_path), str(clean_file))
    try:
        open_in_coreldraw(clean_file)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"launched": True, "path": str(clean_file)}


@router.get("/files/{file_id}/preview/{kind}/{page}")
def get_preview_image(file_id: str, kind: str, page: int):
    if kind not in ("original", "converted"):
        raise HTTPException(status_code=400, detail="Preview kind must be 'original' or 'converted'.")
    if page < 1:
        raise HTTPException(status_code=400, detail="Page must be >= 1.")
    img_path = PREVIEWS_DIR / file_id / kind / f"page_{page}.png"
    if not img_path.exists():
        raise HTTPException(status_code=404, detail=f"Preview page {page} not found.")
    return FileResponse(path=str(img_path), media_type="image/png")
