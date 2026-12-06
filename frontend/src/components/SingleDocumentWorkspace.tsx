import { useRef, useState } from 'react'
import {
  AlertCircle,
  ArrowRight,
  Code2,
  FileCode,
  FileSpreadsheet,
  FileText,
  FileType2,
  Image as ImageIcon,
  Loader2,
  Presentation,
  ScanLine,
  Sparkles,
  Table2,
  UploadCloud,
  X,
} from 'lucide-react'
import {
  ACCEPT_ATTRIBUTE,
  ACCEPTED_INPUT_EXTENSIONS,
  FIDELITY_PROFILES,
  FORMAT_META,
  formatBytes,
  getAllowedTargets,
  normalizeExt,
} from '../constants/formats'
import type {
  ConversionOptions,
  FidelityProfile,
  FormatsResponse,
  InspectResponse,
  JobStatusResponse,
} from '../types/api'
import { ConversionProgress } from './ConversionProgress'
import { VisualPreviewer } from './VisualPreviewer'

interface SingleDocumentWorkspaceProps {
  formats: FormatsResponse
  inspect: InspectResponse | null
  inspecting: boolean
  inspectError: string | null
  targetFormat: string
  fidelityProfile: FidelityProfile
  converting: boolean
  activeJob: JobStatusResponse | null
  convertError: string | null
  options: ConversionOptions
  onFileSelected: (file: File) => void
  onClearDocument: () => void
  onTargetFormatChange: (fmt: string) => void
  onFidelityProfileChange: (mode: FidelityProfile) => void
  onStartConvert: () => void
}

function getFormatIcon(ext: string) {
  switch (ext) {
    case 'pdf':
      return FileType2
    case 'html':
    case 'htm':
    case 'xml':
    case 'json':
      return Code2
    case 'md':
      return FileCode
    case 'pptx':
    case 'ppt':
    case 'ppsx':
    case 'pps':
    case 'potx':
    case 'pptm':
    case 'odp':
      return Presentation
    case 'cdr':
    case 'cdt':
    case 'cmx':
    case 'svg':
    case 'psd':
    case 'psb':
    case 'jpg':
    case 'jpeg':
    case 'png':
    case 'webp':
    case 'bmp':
    case 'tif':
    case 'tiff':
    case 'gif':
      return ImageIcon
    case 'xlsx':
    case 'csv':
      return FileSpreadsheet
    default:
      return FileText
  }
}

export function SingleDocumentWorkspace({
  formats,
  inspect,
  inspecting,
  inspectError,
  targetFormat,
  fidelityProfile,
  converting,
  activeJob,
  convertError,
  options,
  onFileSelected,
  onClearDocument,
  onTargetFormatChange,
  onFidelityProfileChange,
  onStartConvert,
}: SingleDocumentWorkspaceProps) {
  const [dragging, setDragging] = useState(false)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    setDragging(false)
    const file = e.dataTransfer.files?.[0]
    if (file) onFileSelected(file)
  }

  const handleInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (file) onFileSelected(file)
    e.target.value = ''
  }

  const isDone =
    activeJob && (activeJob.status === 'done' || activeJob.status === 'completed')

  const allowedTargets = inspect
    ? getAllowedTargets(inspect.ext, formats, inspect.recommended_targets)
    : []
  const recommendedSet = new Set((inspect?.recommended_targets || []).map(normalizeExt))

  return (
    <div className="max-w-6xl mx-auto p-6 space-y-6">
      {/* Hidden file input */}
      <input
        ref={fileInputRef}
        type="file"
        accept={ACCEPT_ATTRIBUTE}
        onChange={handleInputChange}
        className="hidden"
      />

      {/* Dropzone (Full when no file inspected, or compact bar when file loaded) */}
      {!inspect && !inspecting && (
        <div
          onDragOver={(e) => {
            e.preventDefault()
            setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={handleDrop}
          onClick={() => fileInputRef.current?.click()}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') fileInputRef.current?.click()
          }}
          className={`rounded-xl border-2 border-dashed p-10 text-center transition-all cursor-pointer ${
            dragging
              ? 'border-dm-accent bg-dm-tint/60 scale-[1.005]'
              : 'border-dm-border bg-dm-card hover:border-dm-accent/60 hover:bg-dm-subtle'
          }`}
        >
          <div className="mx-auto w-12 h-12 rounded-xl bg-dm-tint text-dm-accent flex items-center justify-center mb-4">
            <UploadCloud className="w-6 h-6" />
          </div>
          <h1 className="text-lg font-semibold text-dm-text tracking-tight">
            Drop a document to inspect & convert
          </h1>
          <p className="text-sm text-dm-secondary mt-1.5 max-w-xl mx-auto">
            Click to browse or drag any supported document. DocMorph automatically extracts font
            fingerprints, color palettes, and page backgrounds before converting.
          </p>
          <div className="mt-5 flex flex-wrap items-center justify-center gap-1.5 max-w-2xl mx-auto">
            {ACCEPTED_INPUT_EXTENSIONS.map((ext) => (
              <span
                key={ext}
                className="font-mono-metric text-[11px] px-2 py-0.5 rounded bg-dm-canvas border border-dm-border text-dm-secondary"
              >
                {ext}
              </span>
            ))}
          </div>
        </div>
      )}

      {/* Inspecting Loader */}
      {inspecting && (
        <div className="rounded-xl border border-dm-border bg-dm-card p-10 flex flex-col items-center justify-center gap-3">
          <Loader2 className="w-7 h-7 text-dm-accent animate-spin" />
          <div className="text-sm font-medium text-dm-text">
            Inspecting document typography, colors & layout...
          </div>
          <div className="text-xs text-dm-secondary">Generating page previews & format fingerprint</div>
        </div>
      )}

      {/* Inspect Error */}
      {inspectError && (
        <div className="rounded-xl border border-dm-error/40 bg-dm-error/10 p-4 flex items-start gap-3 text-sm text-dm-error">
          <AlertCircle className="w-5 h-5 shrink-0 mt-0.5" />
          <div className="min-w-0 flex-1">
            <div className="font-semibold">Document inspection failed</div>
            <div className="text-xs mt-0.5 opacity-90">{inspectError}</div>
          </div>
        </div>
      )}

      {/* Inspected Document Card + Controls */}
      {inspect && !inspecting && (
        <>
          {/* Source Document Bar */}
          <div className="rounded-xl border border-dm-border bg-dm-card p-4 flex flex-wrap items-center justify-between gap-4">
            <div className="flex items-center gap-3.5 min-w-0">
              <div className="w-11 h-11 rounded-lg bg-dm-tint border border-dm-accent/20 flex items-center justify-center shrink-0">
                <span className="font-mono-metric text-xs font-bold uppercase text-dm-accent">
                  .{normalizeExt(inspect.ext)}
                </span>
              </div>
              <div className="min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="text-sm font-semibold text-dm-text truncate max-w-md">
                    {inspect.filename}
                  </span>
                  {inspect.is_scanned && (
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-dm-warning/15 text-dm-warning border border-dm-warning/30">
                      <ScanLine className="w-3 h-3" />
                      Scanned Document
                    </span>
                  )}
                  {inspect.fingerprint.has_page_background && (
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium bg-dm-tint text-dm-accent">
                      Page Background
                    </span>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-3 mt-1 text-xs text-dm-secondary">
                  <span className="font-mono-metric">{formatBytes(inspect.size_bytes)}</span>
                  <span>•</span>
                  <span className="font-mono-metric">
                    {inspect.page_count} {inspect.page_count === 1 ? 'page' : 'pages'}
                  </span>
                  <span>•</span>
                  <span className="font-mono-metric">
                    {inspect.fingerprint.fonts.length}{' '}
                    {inspect.fingerprint.fonts.length === 1 ? 'font' : 'fonts'}
                  </span>
                  {inspect.fingerprint.has_images && (
                    <>
                      <span>•</span>
                      <span className="inline-flex items-center gap-1">
                        <ImageIcon className="w-3 h-3" /> Images
                      </span>
                    </>
                  )}
                  {inspect.fingerprint.has_tables && (
                    <>
                      <span>•</span>
                      <span className="inline-flex items-center gap-1">
                        <Table2 className="w-3 h-3" /> Tables
                      </span>
                    </>
                  )}
                </div>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                disabled={converting}
                className="px-3 py-1.5 rounded-lg border border-dm-border bg-dm-canvas hover:bg-dm-tint/50 text-xs font-medium text-dm-text transition-colors cursor-pointer disabled:opacity-50"
              >
                Replace File
              </button>
              <button
                type="button"
                onClick={onClearDocument}
                disabled={converting}
                title="Clear current document"
                className="p-1.5 rounded-lg border border-dm-border bg-dm-canvas hover:text-dm-error text-dm-secondary transition-colors cursor-pointer disabled:opacity-50"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>

          {/* Configuration Grid (hidden once finished? Keep accessible or show below/above previewer!) */}
          {!isDone && (
            <div className="space-y-5">
              {/* Target Format Selector */}
              <div className="rounded-xl border border-dm-border bg-dm-card p-5 space-y-3.5">
                <div className="flex items-center justify-between">
                  <div>
                    <h2 className="text-sm font-semibold text-dm-text">Target Format</h2>
                    <p className="text-xs text-dm-secondary mt-0.5">
                      Supported output formats for{' '}
                      <span className="font-mono-metric text-dm-text">
                        .{normalizeExt(inspect.ext)}
                      </span>{' '}
                      based on engine matrix
                    </p>
                  </div>
                  <span className="font-mono-metric text-xs text-dm-secondary">
                    {allowedTargets.length} targets available
                  </span>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-2.5">
                  {allowedTargets.map((ext) => {
                    const meta = FORMAT_META[ext] || {
                      ext,
                      label: ext.toUpperCase(),
                      category: 'Document',
                      description: `${ext.toUpperCase()} output`,
                    }
                    const Icon = getFormatIcon(ext)
                    const selected = targetFormat === ext
                    const isRecommended = recommendedSet.has(ext)
                    return (
                      <button
                        key={ext}
                        type="button"
                        disabled={converting}
                        onClick={() => onTargetFormatChange(ext)}
                        className={`relative text-left p-3 rounded-xl border transition-all cursor-pointer disabled:opacity-60 ${
                          selected
                            ? 'border-dm-accent bg-dm-tint/70 ring-1 ring-dm-accent'
                            : 'border-dm-border bg-dm-canvas hover:border-dm-accent/40 hover:bg-dm-subtle'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2 mb-1.5">
                          <div
                            className={`w-7 h-7 rounded-lg flex items-center justify-center ${
                              selected ? 'bg-dm-accent text-white' : 'bg-dm-card text-dm-secondary border border-dm-border'
                            }`}
                          >
                            <Icon className="w-4 h-4" />
                          </div>
                          {isRecommended && (
                            <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-full text-[10px] font-medium bg-dm-success/15 text-dm-success">
                              <Sparkles className="w-2.5 h-2.5" />
                              Best
                            </span>
                          )}
                        </div>
                        <div className="flex items-baseline gap-1.5">
                          <span className="text-xs font-semibold text-dm-text">{meta.label}</span>
                          <span className="font-mono-metric text-[10px] text-dm-secondary">
                            .{ext}
                          </span>
                        </div>
                        <div className="text-[11px] text-dm-secondary mt-0.5 truncate">
                          {meta.description}
                        </div>
                      </button>
                    )
                  })}
                </div>

                {targetFormat === 'cdr' && (
                  <div className="rounded-lg border border-dm-warning/40 bg-dm-warning/10 px-3 py-2 text-[11px] text-dm-text flex items-center justify-between gap-3">
                    <span>
                      Native <span className="font-mono-metric font-semibold">.CDR</span> export requires CorelDRAW open &amp; COM-enabled on Windows. For instant CorelDRAW-editable vectors on any PC, use{' '}
                      <span className="font-mono-metric font-semibold">.SVG</span>.
                    </span>
                    {allowedTargets.includes('svg') && (
                      <button
                        type="button"
                        onClick={() => onTargetFormatChange('svg')}
                        className="shrink-0 px-2.5 py-1 rounded-md bg-dm-accent text-white font-medium hover:opacity-90 transition-opacity cursor-pointer"
                      >
                        Switch to SVG
                      </button>
                    )}
                  </div>
                )}
              </div>

              {/* Fidelity Profile Selector */}
              <div className="rounded-xl border border-dm-border bg-dm-card p-5 space-y-3.5">
                <div className="flex items-center justify-between">
                  <div>
                    <h2 className="text-sm font-semibold text-dm-text">Fidelity Profile</h2>
                    <p className="text-xs text-dm-secondary mt-0.5">
                      Choose how DocMorph reconstructs typography, layout boxes, and scanned pages
                    </p>
                  </div>
                  {Object.keys(options.font_overrides).length > 0 && (
                    <span className="font-mono-metric text-[11px] px-2 py-0.5 rounded-full bg-dm-tint text-dm-accent">
                      {Object.keys(options.font_overrides).length} font override(s)
                    </span>
                  )}
                </div>

                <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                  {FIDELITY_PROFILES.map((profile) => {
                    const selected = fidelityProfile === profile.id
                    return (
                      <button
                        key={profile.id}
                        type="button"
                        disabled={converting}
                        onClick={() => onFidelityProfileChange(profile.id)}
                        className={`text-left p-3.5 rounded-xl border transition-all cursor-pointer disabled:opacity-60 ${
                          selected
                            ? 'border-dm-accent bg-dm-tint/70 ring-1 ring-dm-accent'
                            : 'border-dm-border bg-dm-canvas hover:border-dm-accent/40'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-semibold text-dm-text">{profile.title}</span>
                          <span
                            className={`font-mono-metric text-[10px] px-2 py-0.5 rounded-full ${
                              selected
                                ? 'bg-dm-accent text-white'
                                : 'bg-dm-card border border-dm-border text-dm-secondary'
                            }`}
                          >
                            {profile.badge}
                          </span>
                        </div>
                        <p className="text-xs text-dm-secondary mt-1.5 leading-relaxed">
                          {profile.description}
                        </p>
                      </button>
                    )
                  })}
                </div>
              </div>

              {/* Convert CTA / Live Multi-Stage Progress */}
              <div className="rounded-xl border border-dm-border bg-dm-card p-5 space-y-4">
                {converting && activeJob ? (
                  <ConversionProgress
                    stage={activeJob.stage}
                    status={activeJob.status}
                    progress={activeJob.progress}
                    message={activeJob.message}
                  />
                ) : (
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                    <div className="space-y-0.5">
                      <div className="text-sm font-semibold text-dm-text flex items-center gap-2">
                        <span className="font-mono-metric uppercase text-dm-secondary">
                          .{normalizeExt(inspect.ext)}
                        </span>
                        <ArrowRight className="w-3.5 h-3.5 text-dm-accent" />
                        <span className="font-mono-metric uppercase text-dm-accent">
                          .{targetFormat}
                        </span>
                        <span className="text-xs font-normal text-dm-secondary">
                          ({FIDELITY_PROFILES.find((p) => p.id === fidelityProfile)?.title})
                        </span>
                      </div>
                      <div className="text-xs text-dm-secondary">
                        DPI <span className="font-mono-metric">{options.dpi}</span> •{' '}
                        {options.preserve_background ? 'Preserve Backgrounds' : 'Standard Background'} •{' '}
                        {options.auto_ocr ? `Auto-OCR (${options.ocr_lang.toUpperCase()})` : 'OCR Off'}
                      </div>
                    </div>

                    <button
                      type="button"
                      onClick={onStartConvert}
                      disabled={!targetFormat || converting}
                      className="inline-flex items-center justify-center gap-2 px-6 py-2.5 rounded-xl bg-dm-accent hover:bg-dm-accent-hover text-white text-sm font-semibold shadow-sm transition-colors cursor-pointer disabled:opacity-50"
                    >
                      <span>Convert Document</span>
                      <ArrowRight className="w-4 h-4" />
                    </button>
                  </div>
                )}

                {convertError && (
                  <div className="rounded-lg border border-dm-error/40 bg-dm-error/10 p-3 flex items-start justify-between gap-3 text-xs text-dm-error">
                    <div className="flex items-start gap-2.5">
                      <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                      <div>{convertError}</div>
                    </div>
                    {convertError.includes('CorelDRAW') && allowedTargets.includes('svg') && (
                      <button
                        type="button"
                        onClick={() => onTargetFormatChange('svg')}
                        className="shrink-0 px-2.5 py-1 rounded-md bg-dm-accent text-white text-[11px] font-medium hover:opacity-90 transition-opacity cursor-pointer"
                      >
                        Select SVG Vector
                      </button>
                    )}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Side-by-Side Visual Previewer after completion */}
          {isDone && activeJob && (
            <VisualPreviewer
              job={activeJob}
              fallbackOriginalPreviews={inspect.preview_pages}
              sourceFilename={inspect.filename}
              onConvertAnother={onClearDocument}
            />
          )}
        </>
      )}
    </div>
  )
}
