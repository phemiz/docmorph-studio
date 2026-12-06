import { useCallback, useRef, useState } from 'react'
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  Columns2,
  Download,
  ExternalLink,
  Link2,
  Link2Off,
  Loader2,
  RotateCcw,
  Sliders,
  Sparkles,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import { getJobDownloadUrl, openJobInCorelDraw, resolveApiUrl } from '../api/client'
import { formatDurationMs } from '../constants/formats'
import type { JobStatusResponse } from '../types/api'

const ZOOM_LEVELS = [50, 75, 100, 125, 150, 200] as const

interface VisualPreviewerProps {
  job: JobStatusResponse
  fallbackOriginalPreviews?: string[]
  sourceFilename?: string
  onConvertAnother: () => void
}

export function VisualPreviewer({
  job,
  fallbackOriginalPreviews = [],
  sourceFilename,
  onConvertAnother,
}: VisualPreviewerProps) {
  const [viewMode, setViewMode] = useState<'side-by-side' | 'overlay'>('side-by-side')
  const [syncScroll, setSyncScroll] = useState(false)
  const [zoom, setZoom] = useState<number>(100)
  const [pageIdx, setPageIdx] = useState(0)
  const [sliderPos, setSliderPos] = useState(50)
  const [showWarnings, setShowWarnings] = useState(false)
  const [openingCorel, setOpeningCorel] = useState(false)
  const [corelMsg, setCorelMsg] = useState<string | null>(null)

  const leftPaneRef = useRef<HTMLDivElement | null>(null)
  const rightPaneRef = useRef<HTMLDivElement | null>(null)
  const isSyncingRef = useRef(false)
  const overlayRef = useRef<HTMLDivElement | null>(null)

  const originalPages =
    job.original_previews && job.original_previews.length > 0
      ? job.original_previews
      : fallbackOriginalPreviews
  const convertedPages = job.converted_previews || []
  const totalPages = Math.max(originalPages.length, convertedPages.length, 1)
  const safePageIdx = Math.min(pageIdx, totalPages - 1)

  const origUrl = resolveApiUrl(originalPages[safePageIdx])
  const convUrl = resolveApiUrl(convertedPages[safePageIdx])

  const handleSyncScroll = useCallback(
    (source: 'left' | 'right') => {
      if (!syncScroll || isSyncingRef.current) return
      const srcEl = source === 'left' ? leftPaneRef.current : rightPaneRef.current
      const dstEl = source === 'left' ? rightPaneRef.current : leftPaneRef.current
      if (!srcEl || !dstEl) return

      isSyncingRef.current = true
      const maxSrcTop = Math.max(1, srcEl.scrollHeight - srcEl.clientHeight)
      const maxDstTop = Math.max(1, dstEl.scrollHeight - dstEl.clientHeight)
      const ratioTop = srcEl.scrollTop / maxSrcTop
      dstEl.scrollTop = ratioTop * maxDstTop

      const maxSrcLeft = Math.max(1, srcEl.scrollWidth - srcEl.clientWidth)
      const maxDstLeft = Math.max(1, dstEl.scrollWidth - dstEl.clientWidth)
      const ratioLeft = srcEl.scrollLeft / maxSrcLeft
      dstEl.scrollLeft = ratioLeft * maxDstLeft

      requestAnimationFrame(() => {
        isSyncingRef.current = false
      })
    },
    [syncScroll],
  )

  const handleOverlayPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.buttons !== 1) return
    const rect = overlayRef.current?.getBoundingClientRect()
    if (!rect) return
    const pct = ((e.clientX - rect.left) / rect.width) * 100
    setSliderPos(Math.max(2, Math.min(98, pct)))
  }

  const fidelityScore = job.fidelity_score
  const isHighFidelity = fidelityScore !== null && fidelityScore !== undefined && fidelityScore >= 85
  const warnings = job.warnings || []
  const downloadHref = getJobDownloadUrl(job.job_id, job.download_url)
  const outExt = (job.output_filename || '').split('.').pop()?.toLowerCase() || ''
  const canOpenInCorel = ['svg', 'cdr', 'pdf', 'psd'].includes(outExt)

  const handleOpenInCorel = async () => {
    setOpeningCorel(true)
    setCorelMsg(null)
    try {
      await openJobInCorelDraw(job.job_id)
      setCorelMsg('Launched in CorelDRAW — press Ctrl+U (Ungroup All) inside CorelDRAW to edit individual elements.')
    } catch (err) {
      setCorelMsg(err instanceof Error ? err.message : 'Unable to launch CorelDRAW.')
    } finally {
      setOpeningCorel(false)
    }
  }

  const zoomIdx = ZOOM_LEVELS.indexOf(zoom as (typeof ZOOM_LEVELS)[number])

  return (
    <div className="rounded-xl border border-dm-border bg-dm-card overflow-hidden flex flex-col">
      {/* Top Result Banner */}
      <div className="px-4 py-3 border-b border-dm-border bg-dm-subtle flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          {/* Fidelity Score Pill */}
          {fidelityScore !== null && fidelityScore !== undefined ? (
            <div
              className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-semibold border ${
                isHighFidelity
                  ? 'bg-dm-success/12 text-dm-success border-dm-success/30'
                  : 'bg-dm-warning/12 text-dm-warning border-dm-warning/30'
              }`}
            >
              <Sparkles className="w-3.5 h-3.5" />
              <span>Visual Fidelity</span>
              <span className="font-mono-metric">{fidelityScore.toFixed(1)}%</span>
            </div>
          ) : (
            <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-medium bg-dm-tint text-dm-accent">
              Conversion Complete
            </div>
          )}

          {/* Elapsed Time */}
          <div className="text-xs text-dm-secondary">
            Elapsed:{' '}
            <span className="font-mono-metric font-medium text-dm-text">
              {formatDurationMs(job.elapsed_ms)}
            </span>
          </div>

          {/* Warnings Tooltip / Popover */}
          {warnings.length > 0 && (
            <div className="relative">
              <button
                type="button"
                onClick={() => setShowWarnings((prev) => !prev)}
                onMouseEnter={() => setShowWarnings(true)}
                onMouseLeave={() => setShowWarnings(false)}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-medium bg-dm-warning/15 text-dm-warning border border-dm-warning/30 cursor-pointer"
              >
                <AlertTriangle className="w-3.5 h-3.5" />
                <span className="font-mono-metric">{warnings.length}</span>
                <span>{warnings.length === 1 ? 'Warning' : 'Warnings'}</span>
              </button>

              {showWarnings && (
                <div className="absolute left-0 top-full mt-1.5 z-30 w-80 rounded-lg border border-dm-border bg-dm-card shadow-lg p-3 space-y-1.5">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-dm-warning">
                    Conversion Notes
                  </div>
                  <ul className="space-y-1 text-xs text-dm-text list-disc pl-4">
                    {warnings.map((w, idx) => (
                      <li key={idx}>{w}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          )}
        </div>

        {/* Action Buttons */}
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={onConvertAnother}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-dm-border bg-dm-card hover:bg-dm-canvas text-xs font-medium text-dm-text transition-colors cursor-pointer"
          >
            <RotateCcw className="w-3.5 h-3.5" />
            <span>Convert Another</span>
          </button>
          {canOpenInCorel && (
            <button
              type="button"
              disabled={openingCorel}
              onClick={() => void handleOpenInCorel()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-dm-accent/40 bg-dm-tint hover:bg-dm-accent hover:text-white text-dm-accent text-xs font-semibold transition-colors cursor-pointer disabled:opacity-50"
            >
              {openingCorel ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <ExternalLink className="w-3.5 h-3.5" />}
              <span>{openingCorel ? 'Opening CorelDRAW...' : 'Open in CorelDRAW'}</span>
            </button>
          )}
          <a
            href={downloadHref}
            download={job.output_filename || undefined}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-dm-accent hover:bg-dm-accent-hover text-white text-xs font-semibold transition-colors shadow-xs"
          >
            <Download className="w-3.5 h-3.5" />
            <span>Download Converted File</span>
          </a>
        </div>
      </div>

      {corelMsg && (
        <div className="px-4 py-2 border-b border-dm-border bg-dm-subtle text-[11px] text-dm-text">
          {corelMsg}
        </div>
      )}

      {job.output_filename?.toLowerCase().endsWith('.svg') && (
        <div className="px-4 py-2 border-b border-dm-border bg-dm-tint/50 text-[11px] text-dm-text flex items-center gap-2">
          <Sparkles className="w-3.5 h-3.5 text-dm-accent shrink-0" />
          <span>
            <strong>Why does Windows show a Firefox/Browser icon?</strong> Windows gives <span className="font-mono-metric">.svg</span> files your default browser&apos;s icon, even though it is a full vector graphics file. Click <strong>Open in CorelDRAW</strong> above, or drag the downloaded <span className="font-mono-metric">.svg</span> directly into an open CorelDRAW workspace (or <em>Right-click → Open with → CorelDRAW</em>) and press <span className="font-mono-metric font-semibold">Ctrl+U</span> (<em>Ungroup All</em>) to edit layers.
          </span>
        </div>
      )}

      {/* Preview Controls Toolbar */}
      <div className="px-4 py-2.5 border-b border-dm-border bg-dm-card flex flex-wrap items-center justify-between gap-3">
        {/* View Mode Switch + Sync Scroll */}
        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-lg border border-dm-border bg-dm-canvas p-0.5">
            <button
              type="button"
              onClick={() => setViewMode('side-by-side')}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium transition-colors cursor-pointer ${
                viewMode === 'side-by-side'
                  ? 'bg-dm-card text-dm-text shadow-xs'
                  : 'text-dm-secondary hover:text-dm-text'
              }`}
            >
              <Columns2 className="w-3.5 h-3.5" />
              <span>Side-by-Side</span>
            </button>
            <button
              type="button"
              onClick={() => setViewMode('overlay')}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs font-medium transition-colors cursor-pointer ${
                viewMode === 'overlay'
                  ? 'bg-dm-card text-dm-text shadow-xs'
                  : 'text-dm-secondary hover:text-dm-text'
              }`}
            >
              <Sliders className="w-3.5 h-3.5" />
              <span>Overlay Compare</span>
            </button>
          </div>

          {viewMode === 'side-by-side' && (
            <button
              type="button"
              onClick={() => setSyncScroll((s) => !s)}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border text-xs font-medium transition-colors cursor-pointer ${
                syncScroll
                  ? 'bg-dm-tint border-dm-accent/30 text-dm-accent'
                  : 'bg-dm-canvas border-dm-border text-dm-secondary hover:text-dm-text'
              }`}
            >
              {syncScroll ? <Link2 className="w-3.5 h-3.5" /> : <Link2Off className="w-3.5 h-3.5" />}
              <span>Sync Scroll</span>
            </button>
          )}
        </div>

        {/* Page Navigation */}
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            disabled={safePageIdx <= 0}
            onClick={() => setPageIdx((p) => Math.max(0, p - 1))}
            className="p-1 rounded-md border border-dm-border bg-dm-canvas text-dm-text disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
            aria-label="Previous page"
          >
            <ChevronLeft className="w-4 h-4" />
          </button>
          <span className="font-mono-metric text-xs text-dm-text px-2">
            Page {safePageIdx + 1} of {totalPages}
          </span>
          <button
            type="button"
            disabled={safePageIdx >= totalPages - 1}
            onClick={() => setPageIdx((p) => Math.min(totalPages - 1, p + 1))}
            className="p-1 rounded-md border border-dm-border bg-dm-canvas text-dm-text disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
            aria-label="Next page"
          >
            <ChevronRight className="w-4 h-4" />
          </button>
        </div>

        {/* Zoom Controls */}
        <div className="flex items-center gap-1">
          <button
            type="button"
            disabled={zoomIdx <= 0}
            onClick={() => zoomIdx > 0 && setZoom(ZOOM_LEVELS[zoomIdx - 1])}
            className="p-1 rounded-md border border-dm-border bg-dm-canvas text-dm-secondary hover:text-dm-text disabled:opacity-40 cursor-pointer"
            title="Zoom out"
          >
            <ZoomOut className="w-3.5 h-3.5" />
          </button>
          <select
            value={zoom}
            onChange={(e) => setZoom(Number(e.target.value))}
            aria-label="Zoom level"
            className="px-2 py-1 rounded-md border border-dm-border bg-dm-canvas text-xs font-mono-metric text-dm-text focus:outline-none focus:border-dm-accent cursor-pointer"
          >
            {ZOOM_LEVELS.map((z) => (
              <option key={z} value={z}>
                {z}%
              </option>
            ))}
          </select>
          <button
            type="button"
            disabled={zoomIdx >= ZOOM_LEVELS.length - 1}
            onClick={() => zoomIdx < ZOOM_LEVELS.length - 1 && setZoom(ZOOM_LEVELS[zoomIdx + 1])}
            className="p-1 rounded-md border border-dm-border bg-dm-canvas text-dm-secondary hover:text-dm-text disabled:opacity-40 cursor-pointer"
            title="Zoom in"
          >
            <ZoomIn className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Preview Viewport */}
      {viewMode === 'side-by-side' ? (
        <div className="grid grid-cols-1 lg:grid-cols-2 divide-y lg:divide-y-0 lg:divide-x divide-dm-border bg-dm-canvas">
          {/* Original Pane */}
          <div className="flex flex-col min-w-0">
            <div className="px-3.5 py-2 border-b border-dm-border bg-dm-subtle flex items-center justify-between text-xs">
              <span className="font-semibold text-dm-text">Original</span>
              <span className="font-mono-metric text-[11px] text-dm-secondary truncate max-w-52">
                {sourceFilename || job.source_filename || 'Source Document'}
              </span>
            </div>
            <div
              ref={leftPaneRef}
              onScroll={() => handleSyncScroll('left')}
              className="h-[520px] overflow-auto p-5 flex justify-center items-start bg-dm-canvas"
            >
              {origUrl ? (
                <img
                  src={origUrl}
                  alt={`Original page ${safePageIdx + 1}`}
                  style={{ width: `${zoom}%`, maxWidth: 'none' }}
                  className="rounded border border-dm-border shadow-sm bg-white"
                />
              ) : (
                <div className="m-auto text-xs text-dm-secondary">No original preview available</div>
              )}
            </div>
          </div>

          {/* Converted Pane */}
          <div className="flex flex-col min-w-0">
            <div className="px-3.5 py-2 border-b border-dm-border bg-dm-subtle flex items-center justify-between text-xs">
              <span className="font-semibold text-dm-text">Converted</span>
              <span className="font-mono-metric text-[11px] text-dm-accent truncate max-w-52">
                {job.output_filename || 'Converted Output'}
              </span>
            </div>
            <div
              ref={rightPaneRef}
              onScroll={() => handleSyncScroll('right')}
              className="h-[520px] overflow-auto p-5 flex justify-center items-start bg-dm-canvas"
            >
              {convUrl ? (
                <img
                  src={convUrl}
                  alt={`Converted page ${safePageIdx + 1}`}
                  style={{ width: `${zoom}%`, maxWidth: 'none' }}
                  className="rounded border border-dm-border shadow-sm bg-white"
                />
              ) : (
                <div className="m-auto text-xs text-dm-secondary">No converted preview available</div>
              )}
            </div>
          </div>
        </div>
      ) : (
        /* Interactive Overlay Compare Slider Mode */
        <div className="bg-dm-canvas p-5 flex flex-col items-center gap-3">
          <div className="w-full max-w-3xl flex items-center justify-between text-xs text-dm-secondary">
            <span>
              Left: <strong className="text-dm-text">Original</strong>
            </span>
            <div className="flex items-center gap-2">
              <span>Split:</span>
              <input
                type="range"
                min={2}
                max={98}
                value={sliderPos}
                onChange={(e) => setSliderPos(Number(e.target.value))}
                className="w-32 accent-dm-accent cursor-pointer"
                aria-label="Overlay split position"
              />
              <span className="font-mono-metric text-dm-text w-9 text-right">
                {Math.round(sliderPos)}%
              </span>
            </div>
            <span>
              Right: <strong className="text-dm-accent">Converted</strong>
            </span>
          </div>

          <div className="w-full max-h-[540px] overflow-auto flex justify-center">
            <div
              ref={overlayRef}
              onPointerMove={handleOverlayPointerMove}
              onPointerDown={(e) => {
                const rect = overlayRef.current?.getBoundingClientRect()
                if (!rect) return
                const pct = ((e.clientX - rect.left) / rect.width) * 100
                setSliderPos(Math.max(2, Math.min(98, pct)))
              }}
              style={{ width: `${zoom}%`, maxWidth: zoom <= 100 ? '720px' : 'none' }}
              className="relative select-none rounded border border-dm-border shadow-sm bg-white overflow-hidden cursor-ew-resize shrink-0"
            >
              {/* Base layer: Converted */}
              {convUrl ? (
                <img
                  src={convUrl}
                  alt={`Converted overlay page ${safePageIdx + 1}`}
                  className="block w-full h-auto pointer-events-none"
                />
              ) : (
                <div className="h-96 flex items-center justify-center text-xs text-dm-secondary">
                  No converted preview
                </div>
              )}

              {/* Clipped top layer: Original */}
              {origUrl && (
                <div
                  className="absolute inset-0 overflow-hidden pointer-events-none"
                  style={{ clipPath: `inset(0 ${100 - sliderPos}% 0 0)` }}
                >
                  <img
                    src={origUrl}
                    alt={`Original overlay page ${safePageIdx + 1}`}
                    className="block w-full h-auto"
                  />
                </div>
              )}

              {/* Split divider handle */}
              <div
                className="absolute top-0 bottom-0 w-0.5 bg-dm-accent shadow-sm pointer-events-none"
                style={{ left: `${sliderPos}%` }}
              >
                <div className="absolute top-1/2 -translate-x-1/2 -translate-y-1/2 w-7 h-7 rounded-full bg-dm-accent text-white flex items-center justify-center shadow-md border-2 border-white">
                  <Sliders className="w-3.5 h-3.5" />
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
