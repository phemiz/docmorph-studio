from __future__ import annotations
from typing import Dict, List, Optional, Any
from pydantic import BaseModel, Field


class FontFingerprint(BaseModel):
    name: str
    raw_names: List[str] = Field(default_factory=list)
    installed: bool = False
    suggested_fallback: str = "Calibri"
    styles: List[str] = Field(default_factory=list)
    sizes_pt: List[float] = Field(default_factory=list)


class DocumentFingerprint(BaseModel):
    fonts: List[FontFingerprint] = Field(default_factory=list)
    text_colors: List[str] = Field(default_factory=list)
    background_colors: List[str] = Field(default_factory=list)
    has_page_background: bool = False
    page_background_color: Optional[str] = None
    has_images: bool = False
    has_tables: bool = False


class InspectResponse(BaseModel):
    file_id: str
    filename: str
    ext: str
    size_bytes: int
    page_count: int
    is_scanned: bool = False
    fingerprint: DocumentFingerprint
    recommended_targets: List[str] = Field(default_factory=list)
    preview_pages: List[str] = Field(default_factory=list)


class TextReplacement(BaseModel):
    find: str = ""
    replace: str = ""


class ConversionOptions(BaseModel):
    font_overrides: Dict[str, str] = Field(default_factory=dict)
    color_overrides: Dict[str, str] = Field(default_factory=dict)
    text_replacements: List[TextReplacement] = Field(default_factory=list)
    preserve_background: bool = True
    embed_fonts: bool = True
    auto_ocr: bool = True
    ocr_lang: str = "en"
    page_range: str = ""
    dpi: int = 200
    theme: str = "paper"
    text_theme: Optional[str] = None

    @property
    def effective_theme(self) -> str:
        return self.text_theme or self.theme or "paper"


class ConvertRequest(BaseModel):
    file_id: str
    target_format: str
    mode: str = "flow"
    options: ConversionOptions = Field(default_factory=ConversionOptions)


class ConvertResponse(BaseModel):
    job_id: str
    status: str


class JobStatusResponse(BaseModel):
    job_id: str
    file_id: str = ""
    source_filename: str = ""
    source_ext: str = ""
    target_format: str = ""
    mode: str = "flow"
    status: str
    stage: str
    progress: int
    message: str = ""
    fidelity_score: Optional[float] = None
    elapsed_ms: Optional[int] = None
    original_previews: List[str] = Field(default_factory=list)
    converted_previews: List[str] = Field(default_factory=list)
    download_url: Optional[str] = None
    output_filename: Optional[str] = None
    warnings: List[str] = Field(default_factory=list)
    error: Optional[str] = None
    created_at: str = ""


class BatchConvertRequest(BaseModel):
    items: List[ConvertRequest]


class BatchConvertResponse(BaseModel):
    batch_id: str
    job_ids: List[str]


class BatchStatusResponse(BaseModel):
    batch_id: str
    status: str
    jobs: List[JobStatusResponse]
