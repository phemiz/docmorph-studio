export type ThemeMode = 'daylight' | 'midnight'
export type StudioMode = 'single' | 'batch' | 'history'
export type FidelityProfile = 'exact' | 'flow' | 'ocr'
export type PdfTextTheme = 'paper' | 'cream' | 'midnight'
export type OcrLanguage = 'en' | 'fr' | 'es' | 'de'
export type ImageDpi = 150 | 300 | 600

export interface HealthResponse {
  status: string
  engines?: Record<string, boolean | string>
  version?: string
}

export interface FormatsResponse {
  inputs: string[]
  outputs: string[]
  matrix: Record<string, string[]>
}

export interface SystemFontsResponse {
  fonts: string[]
}

export interface DetectedFont {
  name: string
  raw_names?: string[]
  installed: boolean
  suggested_fallback?: string | null
  styles?: string[]
  sizes_pt?: number[]
}

export interface DocumentFingerprint {
  fonts: DetectedFont[]
  text_colors: string[]
  background_colors: string[]
  has_page_background: boolean
  page_background_color?: string | null
  has_images?: boolean
  has_tables?: boolean
}

export interface InspectResponse {
  file_id: string
  filename: string
  ext: string
  size_bytes: number
  page_count: number
  is_scanned: boolean
  fingerprint: DocumentFingerprint
  recommended_targets: string[]
  preview_pages: string[]
}

export interface TextReplacementItem {
  find: string
  replace: string
}

export interface ConversionOptions {
  preserve_background: boolean
  embed_fonts: boolean
  auto_ocr: boolean
  ocr_lang: OcrLanguage
  page_range: string
  dpi: ImageDpi
  text_theme: PdfTextTheme
  font_overrides: Record<string, string>
  color_overrides?: Record<string, string>
  text_replacements?: TextReplacementItem[]
}

export interface ConvertRequest {
  file_id: string
  target_format: string
  mode: FidelityProfile
  options: ConversionOptions
}

export interface ConvertStartResponse {
  job_id: string
  status: string
}

export interface JobStatusResponse {
  job_id: string
  status: string
  stage?: string
  progress?: number
  message?: string
  fidelity_score?: number | null
  elapsed_ms?: number | null
  original_previews?: string[]
  converted_previews?: string[]
  download_url?: string | null
  output_filename?: string | null
  warnings?: string[]
  error?: string | null
  source_filename?: string
  source_ext?: string
  target_format?: string
  mode?: string
  created_at?: string
}

export interface BatchConvertItem {
  file_id: string
  target_format: string
  mode: FidelityProfile
  options: ConversionOptions
}

export interface BatchConvertResponse {
  batch_id: string
  job_ids: string[]
}

export interface BatchStatusResponse {
  batch_id: string
  status: string
  jobs: JobStatusResponse[]
}

export interface HistoryItem {
  job_id: string
  source_filename?: string
  filename?: string
  source_ext?: string
  ext?: string
  target_format: string
  mode: string
  status: string
  fidelity_score?: number | null
  elapsed_ms?: number | null
  created_at?: string
  timestamp?: string
  download_url?: string | null
  output_filename?: string | null
  warnings?: string[]
}

export interface HistoryResponse {
  items: HistoryItem[]
}

export interface BatchQueueEntry {
  localId: string
  file: File
  inspecting: boolean
  inspectError?: string | null
  inspect?: InspectResponse | null
  targetFormat: string
  mode: FidelityProfile
}

export interface OpenTargetItem {
  id: string
  name: string
  mode: 'offline' | 'online'
  installed: boolean
  recommended: boolean
  description: string
  url?: string | null
  formats: string[]
}

export interface OpenTargetsResponse {
  ext: string
  targets: OpenTargetItem[]
}

export interface OpenInAppResponse {
  launched: boolean
  not_installed?: boolean
  launch_failed?: boolean
  app_name?: string
  mode?: string
  url?: string | null
  saved_path?: string | null
  download_url?: string | null
  export_ext?: string
  page_count?: number
  path?: string | null
  message?: string | null
}
