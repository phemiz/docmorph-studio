from __future__ import annotations

import re
import shutil
import tempfile
import threading
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import List, Optional, Tuple

import fitz

from app.config import PREVIEWS_DIR
from app.converters.design_formats import _is_image_dominated_page
from app.converters.forward import convert_to_pdf
from app.converters.inspector import get_cached_bridge_pdf, set_cached_bridge_pdf
from app.converters.reverse import _cleanup_trailing_blank_docx_pages, convert_pdf_to_doc
from app.models import ConversionOptions
from app.utils.fonts import parse_page_range

_VECTOR_PDF_APPS = {
    "coreldraw",
    "illustrator",
    "affinity_designer",
    "inkscape",
    "vectorpea",
    "figma",
    "canva",
}
_WORD_DOCX_APPS = {
    "word",
    "libreoffice",
    "wps_writer",
    "google_docs",
    "office_online",
}
_SLIDE_PPTX_APPS = {
    "powerpoint",
    "libreoffice_impress",
    "google_slides",
}
_RASTER_MULTIPAGE_PDF_APPS = {
    "photoshop",
    "gimp",
    "photopea",
}
_RASTER_PNG_BUNDLE_APPS = {
    "paintnet",
}
_SPREADSHEET_APPS = {
    "excel",
    "google_sheets",
}


def get_optimal_open_format(app_id: str, current_ext: str) -> str:
    """Resolve the optimal multi-page editing format for the target platform."""
    aid = (app_id or "").strip().lower()
    ext = (current_ext or "").strip().lower().lstrip(".")

    if aid in _VECTOR_PDF_APPS:
        return "pdf"
    if aid == "boxy_svg":
        return "svg"
    if aid in _WORD_DOCX_APPS:
        if aid == "office_online" and ext in ("xlsx", "csv"):
            return "xlsx"
        if aid == "office_online" and ext in ("pptx", "ppt", "ppsx", "odp"):
            return "pptx"
        return "docx"
    if aid in _SLIDE_PPTX_APPS:
        return "pptx"
    if aid in _SPREADSHEET_APPS:
        return "xlsx" if ext in ("xlsx", "csv") else "docx"
    if aid in _RASTER_MULTIPAGE_PDF_APPS:
        if ext in ("psd", "psb") and aid in ("photoshop", "photopea"):
            return ext
        return "pdf"
    if aid in _RASTER_PNG_BUNDLE_APPS:
        return "png_bundle"
    return ext or "pdf"


_PAGE_G_OPEN_RE = re.compile(
    r'<g\s+id="Page_(\d+)"\s+data-page="(\d+)"\s+data-width="([^"]+)"\s+data-height="([^"]+)"[^>]*>'
)
_SVG_PREVIEW_LOCK = threading.Lock()


def _split_svg_page_fragments(svg_path: Path) -> List[str]:
    """
    Split a composite multi-page SVG (<g id="Page_N" data-width="..." data-height="...">
    or legacy nested <svg x="0" y="..."> children) into standalone single-page SVG XML strings
    so each renders cleanly onto its own dedicated PDF or preview page at (0, 0).
    """
    raw_txt = svg_path.read_text(encoding="utf-8", errors="ignore")

    # Fast zero-DOM split for our standard <g id="Page_N" data-page="N" ...> composite pages
    matches = list(_PAGE_G_OPEN_RE.finditer(raw_txt))
    if matches:
        pages_xml: List[str] = []
        root_close = raw_txt.rfind("</svg>")
        for i, m in enumerate(matches):
            w_s = m.group(3)
            h_s = m.group(4)
            start = m.end()
            end_bound = matches[i + 1].start() if i + 1 < len(matches) else (root_close if root_close != -1 else len(raw_txt))
            chunk = raw_txt[start:end_bound].rstrip()
            if chunk.endswith("</g>"):
                chunk = chunk[:-4].rstrip()
            pages_xml.append(
                f'<?xml version="1.0" encoding="UTF-8"?>\n'
                f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
                f'version="1.1" width="{w_s}" height="{h_s}" viewBox="0 0 {w_s} {h_s}">\n'
                f"{chunk}\n</svg>"
            )
        if pages_xml:
            return pages_xml

    # Legacy nested <svg x="0" y="..."> fallback
    try:
        SVG_NS = "http://www.w3.org/2000/svg"
        XLINK_NS = "http://www.w3.org/1999/xlink"
        ET.register_namespace("", SVG_NS)
        ET.register_namespace("xlink", XLINK_NS)

        root = ET.fromstring(raw_txt)
        sub_svgs = [ch for ch in list(root) if ch.tag.split("}", 1)[-1].lower() == "svg"]
        if not sub_svgs:
            return [raw_txt]

        pages_xml = []
        for sub in sub_svgs:
            # Reset sub-page origin to (0, 0) cleanly for its dedicated PDF page
            sub_copy = ET.fromstring(ET.tostring(sub, encoding="unicode"))
            sub_copy.set("x", "0")
            sub_copy.set("y", "0")
            if not sub_copy.get("xmlns"):
                sub_copy.set("xmlns", SVG_NS)
            pages_xml.append('<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(sub_copy, encoding="unicode"))
        return pages_xml or [raw_txt]
    except Exception:
        return [raw_txt]


def render_svg_page_previews(
    svg_path: Path,
    preview_id: str,
    kind: str = "converted",
    dpi: int = 120,
    eager_limit: int = 8,
) -> List[str]:
    """
    Generate per-page PNG preview URLs for single or multi-page SVG outputs.
    Only rasterizes the first `eager_limit` pages upfront; remaining pages render lazily on-demand.
    """
    out_dir = PREVIEWS_DIR / preview_id / kind
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("page_*.png"):
        old.unlink()

    frags = _split_svg_page_fragments(svg_path)
    total = len(frags)
    eager = min(total, max(1, eager_limit))
    for i in range(eager):
        svg_doc = fitz.open(stream=frags[i].encode("utf-8"), filetype="svg")
        try:
            if len(svg_doc) > 0:
                pix = svg_doc[0].get_pixmap(dpi=dpi, alpha=False)
                pix.save(str(out_dir / f"page_{i + 1}.png"))
        finally:
            svg_doc.close()
    return [f"/api/files/{preview_id}/preview/{kind}/{i + 1}" for i in range(total)]


def render_single_svg_page_preview(
    svg_path: Path,
    file_id: str,
    kind: str,
    page_num: int,
    dpi: int = 120,
    prefetch_next: int = 2,
) -> Optional[Path]:
    """Lazily render a 1-indexed SVG page fragment preview (plus prefetch) to PNG."""
    out_dir = PREVIEWS_DIR / file_id / kind
    out_dir.mkdir(parents=True, exist_ok=True)
    target_png = out_dir / f"page_{page_num}.png"
    if target_png.exists() and target_png.stat().st_size > 0:
        return target_png

    with _SVG_PREVIEW_LOCK:
        if target_png.exists() and target_png.stat().st_size > 0:
            return target_png
        frags = _split_svg_page_fragments(svg_path)
        total = len(frags)
        if page_num < 1 or page_num > total:
            return None
        end_page = min(total, page_num + max(0, prefetch_next))
        for p_one in range(page_num, end_page + 1):
            p_file = out_dir / f"page_{p_one}.png"
            if not p_file.exists() or p_file.stat().st_size == 0:
                svg_doc = fitz.open(stream=frags[p_one - 1].encode("utf-8"), filetype="svg")
                try:
                    if len(svg_doc) > 0:
                        pix = svg_doc[0].get_pixmap(dpi=dpi, alpha=False)
                        pix.save(str(p_file))
                finally:
                    svg_doc.close()
        return target_png if target_png.exists() else None


def _ensure_pdf14_mediabox_cropbox(
    src_pdf: Path,
    dest_pdf: Path,
    page_range: str = "",
) -> int:
    """
    Copy every page cleanly preserving exact per-page /MediaBox, /CropBox, orientation,
    live text streams, and vector paths in compact PDF 1.4+ compatible output. Returns page count.
    """
    src_doc = fitz.open(str(src_pdf))
    out_doc = fitz.open()
    try:
        indices = parse_page_range(page_range, len(src_doc)) if page_range else list(range(len(src_doc)))
        for idx in indices:
            out_doc.insert_pdf(src_doc, from_page=idx, to_page=idx)
            p_out = out_doc[-1]
            # Guarantee explicit /MediaBox and /CropBox on each distinct PDF page object
            rect = p_out.rect
            p_out.set_mediabox(rect)
            p_out.set_cropbox(rect)

        dest_pdf.parent.mkdir(parents=True, exist_ok=True)
        out_doc.save(
            str(dest_pdf),
            garbage=4,
            deflate=True,
            deflate_images=True,
            deflate_fonts=True,
        )
        return len(out_doc)
    finally:
        src_doc.close()
        out_doc.close()


def _svg_to_multipage_pdf(svg_path: Path, dest_pdf: Path, page_range: str = "") -> int:
    """Convert single-page or multi-page composite SVG into distinct 1:1 compressed PDF pages."""
    fragments = _split_svg_page_fragments(svg_path)
    indices = parse_page_range(page_range, len(fragments)) if page_range else list(range(len(fragments)))
    out_doc = fitz.open()
    try:
        for idx in indices:
            frag = fragments[idx]
            svg_doc = fitz.open(stream=frag.encode("utf-8"), filetype="svg")
            try:
                pdf_bytes = svg_doc.convert_to_pdf()
            finally:
                svg_doc.close()
            p_doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            try:
                out_doc.insert_pdf(p_doc)
                p_out = out_doc[-1]
                p_out.set_mediabox(p_out.rect)
                p_out.set_cropbox(p_out.rect)
            finally:
                p_doc.close()
        dest_pdf.parent.mkdir(parents=True, exist_ok=True)
        out_doc.save(
            str(dest_pdf),
            garbage=4,
            deflate=True,
            deflate_images=True,
            deflate_fonts=True,
        )
        return len(out_doc)
    finally:
        out_doc.close()


def _pdf_has_native_vectors(pdf_path: Path) -> bool:
    doc = fitz.open(str(pdf_path))
    try:
        if len(doc) == 0:
            return False
        return any(not _is_image_dominated_page(doc[i]) for i in range(min(len(doc), 10)))
    finally:
        doc.close()


def _get_or_build_source_bridge_pdf(
    src_path: Path,
    tmpdir_path: Path,
    safe_stem: str,
    options: ConversionOptions,
    file_id: Optional[str] = None,
) -> Path:
    """Return cached bridge PDF if available (without font overrides), else convert once and cache."""
    if not options.font_overrides and file_id:
        cached = get_cached_bridge_pdf(file_id)
        if cached is not None:
            return cached
    tmp_pdf = tmpdir_path / f"{safe_stem}.pdf"
    opts_full = options.model_copy(update={"page_range": ""})
    convert_to_pdf(src_path, tmp_pdf, options=opts_full)
    if not options.font_overrides and file_id and tmp_pdf.exists() and tmp_pdf.stat().st_size > 0:
        set_cached_bridge_pdf(file_id, tmp_pdf, move=False)
    return tmp_pdf


def _build_bridge_pdf(
    src_path: Optional[Path],
    out_path: Path,
    tmpdir_path: Path,
    options: ConversionOptions,
    file_id: Optional[str] = None,
) -> Path:
    """Obtain the highest-fidelity multi-page PDF representation of a job."""
    out_ext = out_path.suffix.lower().lstrip(".")
    src_ext = src_path.suffix.lower().lstrip(".") if src_path and src_path.exists() else ""
    has_live_edits = bool(options.color_overrides or options.text_replacements or options.font_overrides)

    if out_ext == "pdf":
        if options.page_range:
            sliced = tmpdir_path / "sliced_out.pdf"
            _ensure_pdf14_mediabox_cropbox(out_path, sliced, page_range=options.page_range)
            return sliced
        return out_path
    if out_ext == "svg":
        tmp_pdf = tmpdir_path / "svg_pages.pdf"
        if (
            not has_live_edits
            and src_path is not None
            and src_path.exists()
            and src_ext == "pdf"
            and _pdf_has_native_vectors(src_path)
        ):
            _ensure_pdf14_mediabox_cropbox(src_path, tmp_pdf, page_range=options.page_range)
            return tmp_pdf
        if (
            not has_live_edits
            and src_path is not None
            and src_path.exists()
            and src_ext in ("docx", "doc", "odt", "rtf", "html", "htm", "pptx", "ppt", "ppsx", "odp", "xlsx")
        ):
            cached = _get_or_build_source_bridge_pdf(src_path, tmpdir_path, src_path.stem, options, file_id=file_id)
            _ensure_pdf14_mediabox_cropbox(cached, tmp_pdf, page_range=options.page_range)
            return tmp_pdf
        _svg_to_multipage_pdf(out_path, tmp_pdf, page_range=options.page_range)
        return tmp_pdf
    if (
        not has_live_edits
        and src_path is not None
        and src_path.exists()
        and src_ext == "pdf"
    ):
        tmp_pdf = tmpdir_path / "src_pages.pdf"
        _ensure_pdf14_mediabox_cropbox(src_path, tmp_pdf, page_range=options.page_range)
        return tmp_pdf

    tmp_pdf = tmpdir_path / "converted_bridge.pdf"
    convert_to_pdf(out_path, tmp_pdf, options=options)
    return tmp_pdf


def prepare_open_in_export(
    *,
    src_path: Optional[Path],
    out_path: Path,
    orig_filename: str,
    app_id: str,
    dest_dir: Path,
    options: Optional[ConversionOptions] = None,
    file_id: Optional[str] = None,
) -> Tuple[Path, List[Path], Path, str, int]:
    """
    Prepare an optimal, 1:1 multi-page export artifact for the chosen editing platform.

    Returns:
        (launch_primary_path, all_exported_files, download_artifact_path, export_ext, page_count)
    """
    options = options or ConversionOptions()
    dest_dir.mkdir(parents=True, exist_ok=True)
    orig_stem = Path(orig_filename or out_path.name).stem
    safe_stem = "".join(ch if (ch.isalnum() or ch in (" ", "-", "_")) else "_" for ch in orig_stem).strip() or "document"

    out_ext = out_path.suffix.lower().lstrip(".")
    src_ext = src_path.suffix.lower().lstrip(".") if src_path and src_path.exists() else ""
    target_fmt = get_optimal_open_format(app_id, out_ext)
    has_live_edits = bool(options.color_overrides or options.text_replacements or options.font_overrides)

    with tempfile.TemporaryDirectory(prefix="docmorph_open_bridge_") as tmpdir:
        tmpdir_p = Path(tmpdir)

        # 1. Multi-page Vector PDF (CorelDRAW, Illustrator, Affinity Designer, Inkscape, Vectorpea, Photoshop, GIMP, etc.)
        if target_fmt == "pdf":
            dest_pdf = dest_dir / f"{safe_stem}_edit.pdf"
            if out_ext == "pdf":
                page_count = _ensure_pdf14_mediabox_cropbox(out_path, dest_pdf, page_range=options.page_range)
            elif (
                not has_live_edits
                and src_path is not None
                and src_path.exists()
                and src_ext == "pdf"
            ):
                # Preserve the original PDF when opening a PDF-origin job in a PDF editor.
                # Re-exporting the intermediate DOCX can introduce pagination drift or blank pages.
                page_count = _ensure_pdf14_mediabox_cropbox(src_path, dest_pdf, page_range=options.page_range)
            elif out_ext == "svg":
                if (
                    not has_live_edits
                    and src_path is not None
                    and src_path.exists()
                    and src_ext == "pdf"
                    and _pdf_has_native_vectors(src_path)
                ):
                    page_count = _ensure_pdf14_mediabox_cropbox(src_path, dest_pdf, page_range=options.page_range)
                elif (
                    not has_live_edits
                    and src_path is not None
                    and src_path.exists()
                    and src_ext in ("docx", "doc", "odt", "rtf", "html", "htm", "pptx", "ppt", "ppsx", "odp", "xlsx")
                ):
                    bridge_pdf = _get_or_build_source_bridge_pdf(src_path, tmpdir_p, safe_stem, options, file_id=file_id)
                    page_count = _ensure_pdf14_mediabox_cropbox(bridge_pdf, dest_pdf, page_range=options.page_range)
                else:
                    page_count = _svg_to_multipage_pdf(out_path, dest_pdf, page_range=options.page_range)
            elif out_ext in ("cdr", "cdt", "cmx") and src_path is not None and src_ext == "pdf":
                page_count = _ensure_pdf14_mediabox_cropbox(src_path, dest_pdf, page_range=options.page_range)
            else:
                tmp_pdf = tmpdir_p / f"{safe_stem}.pdf"
                convert_to_pdf(out_path, tmp_pdf, options=options)
                page_count = _ensure_pdf14_mediabox_cropbox(tmp_pdf, dest_pdf, page_range=options.page_range)
            return dest_pdf, [dest_pdf], dest_pdf, "pdf", max(1, page_count)

        # 2. Structured Multi-Page DOCX (Microsoft Word, LibreOffice Writer, WPS Writer, Google Docs)
        if target_fmt == "docx":
            dest_docx = dest_dir / f"{safe_stem}_edit.docx"
            if out_ext == "docx" and not options.page_range:
                shutil.copy2(str(out_path), str(dest_docx))
            elif (
                not has_live_edits
                and not options.page_range
                and src_path is not None
                and src_path.exists()
                and src_ext == "docx"
            ):
                shutil.copy2(str(src_path), str(dest_docx))
            else:
                bridge_pdf = _build_bridge_pdf(src_path, out_path, tmpdir_p, options, file_id=file_id)
                # Page slicing already applied inside _build_bridge_pdf if page_range set
                doc_opts = options.model_copy(update={"page_range": ""})
                convert_pdf_to_doc(bridge_pdf, dest_docx, target_format="docx", mode="flow", options=doc_opts)

            # Enforce zero trailing blank pages and measure exact page count from bridge PDF if available
            try:
                from docx import Document
                d = Document(str(dest_docx))
                _cleanup_trailing_blank_docx_pages(d)
                d.save(str(dest_docx))
            except Exception:
                pass

            page_count = 1
            try:
                bridge_pdf = _build_bridge_pdf(src_path, out_path, tmpdir_p, options, file_id=file_id)
                pdf_d = fitz.open(str(bridge_pdf))
                page_count = max(1, len(pdf_d))
                pdf_d.close()
            except Exception:
                pass
            return dest_docx, [dest_docx], dest_docx, "docx", page_count

        # 3. Multi-Slide PPTX (Microsoft PowerPoint, LibreOffice Impress, Google Slides)
        if target_fmt == "pptx":
            dest_pptx = dest_dir / f"{safe_stem}_edit.pptx"
            if out_ext == "pptx" and not options.page_range:
                shutil.copy2(str(out_path), str(dest_pptx))
            elif (
                not has_live_edits
                and not options.page_range
                and src_path is not None
                and src_path.exists()
                and src_ext == "pptx"
            ):
                shutil.copy2(str(src_path), str(dest_pptx))
            else:
                bridge_pdf = _build_bridge_pdf(src_path, out_path, tmpdir_p, options, file_id=file_id)
                doc_opts = options.model_copy(update={"page_range": ""})
                convert_pdf_to_doc(bridge_pdf, dest_pptx, target_format="pptx", mode="flow", options=doc_opts)

            slide_count = 1
            try:
                from pptx import Presentation
                prs = Presentation(str(dest_pptx))
                slide_count = max(1, len(prs.slides))
            except Exception:
                pass
            return dest_pptx, [dest_pptx], dest_pptx, "pptx", slide_count

        # 4. 300 DPI Page-Numbered PNG Bundle (Paint.NET)
        if target_fmt == "png_bundle":
            bridge_pdf = _build_bridge_pdf(src_path, out_path, tmpdir_p, options, file_id=file_id)
            pdf_doc = fitz.open(str(bridge_pdf))
            exported_pngs: List[Path] = []
            try:
                for p_idx, page in enumerate(pdf_doc):
                    pix = page.get_pixmap(dpi=300, alpha=False)
                    png_p = dest_dir / f"{safe_stem}_page_{p_idx + 1}.png"
                    pix.save(str(png_p))
                    exported_pngs.append(png_p)
            finally:
                pdf_doc.close()

            if not exported_pngs:
                raise RuntimeError("No pages rendered for PNG export.")

            if len(exported_pngs) == 1:
                return exported_pngs[0], exported_pngs, exported_pngs[0], "png", 1

            zip_path = dest_dir / f"{safe_stem}_pages_300dpi.zip"
            with zipfile.ZipFile(str(zip_path), "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for png_p in exported_pngs:
                    zf.write(str(png_p), arcname=png_p.name)
            return exported_pngs[0], exported_pngs, zip_path, "zip", len(exported_pngs)

        # 5. Genuine SVG export for Boxy SVG (never relabel a DOCX/PDF as .svg).
        if target_fmt == "svg":
            dest_svg = dest_dir / f"{safe_stem}_edit.svg"
            if (
                not has_live_edits
                and src_path is not None
                and src_path.exists()
                and src_ext == "pdf"
            ):
                bridge_pdf = src_path
            else:
                bridge_pdf = tmpdir_p / f"{safe_stem}_svg_bridge.pdf"
                bridge_opts = options.model_copy(update={"page_range": ""})
                convert_to_pdf(out_path, bridge_pdf, options=bridge_opts)

            from app.converters.design_formats import pdf_to_svg

            pdf_to_svg(bridge_pdf, dest_svg, mode="exact", options=options, warnings=[])
            page_count = len(_split_svg_page_fragments(dest_svg))
            if not dest_svg.exists() or dest_svg.stat().st_size == 0:
                raise RuntimeError("SVG export failed: no SVG artwork was generated.")
            return dest_svg, [dest_svg], dest_svg, "svg", max(1, page_count)

        # 6. Direct Passthrough (system_default / xlsx / psd single-layer)
        dest_file = dest_dir / f"{safe_stem}_edit.{target_fmt}"
        if target_fmt == out_ext:
            shutil.copy2(str(out_path), str(dest_file))
        elif src_path is not None and src_path.exists() and target_fmt == src_ext:
            shutil.copy2(str(src_path), str(dest_file))
        else:
            shutil.copy2(str(out_path), str(dest_file))

        page_count = 1
        try:
            if target_fmt == "pdf":
                d = fitz.open(str(dest_file))
                page_count = max(1, len(d))
                d.close()
        except Exception:
            pass
        return dest_file, [dest_file], dest_file, target_fmt, page_count
