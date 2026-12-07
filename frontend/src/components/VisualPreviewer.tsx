import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Columns2,
  Download,
  ExternalLink,
  FolderCheck,
  Globe,
  Link2,
  Link2Off,
  Loader2,
  Monitor,
  RotateCcw,
  Sliders,
  Sparkles,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import { fetchOpenTargets, getJobDownloadUrl, openJobInApp, resolveApiUrl } from '../api/client'
import { formatDurationMs } from '../constants/formats'
import type { JobStatusResponse, OpenTargetItem } from '../types/api'

const ZOOM_LEVELS = [50, 75, 100, 125, 150, 200] as const

interface VisualPreviewerProps {
  job: JobStatusResponse
  fallbackOriginalPreviews?: string[]
  sourceFilename?: string
  onConvertAnother: () => void
}

interface LaunchFeedback {
  kind: 'success' | 'error' | 'fallback'
  text: string
  savedPath?: string | null
  url?: string | null
  downloadUrl?: string | null
  exportExt?: string
  pageCount?: number
  failedAppId?: string
  failedAppName?: string
}

function getFallbackOpenTargets(ext: string): OpenTargetItem[] {
  const e = ext.toLowerCase().replace(/^\./, '')
  const isVector = ['svg', 'cdr', 'cdt', 'cmx', 'pdf'].includes(e)
  const isRaster = ['psd', 'psb', 'png', 'jpg', 'jpeg', 'webp', 'bmp', 'tif', 'tiff'].includes(e)
  const isWordDoc = ['docx', 'doc', 'odt', 'rtf', 'txt', 'md', 'html'].includes(e)
  const isSlides = ['pptx', 'ppt', 'ppsx', 'pps', 'potx', 'pptm', 'odp'].includes(e)
  const isSheet = ['xlsx', 'csv'].includes(e)

  return [
    {
      id: 'coreldraw',
      name: 'CorelDRAW',
      mode: 'offline',
      installed: false,
      recommended: isVector,
      description: 'Exports 1:1 multi-page vector PDF (separate Page tabs & live text)',
      formats: ['svg', 'cdr', 'pdf', 'psd', 'docx', 'pptx'],
    },
    {
      id: 'illustrator',
      name: 'Adobe Illustrator',
      mode: 'offline',
      installed: false,
      recommended: isVector,
      description: 'Exports 1:1 multi-artboard vector PDF with editable paths',
      formats: ['svg', 'pdf', 'cdr', 'eps', 'ai', 'psd'],
    },
    {
      id: 'affinity_designer',
      name: 'Affinity Designer',
      mode: 'offline',
      installed: false,
      recommended: false,
      description: 'Exports 1:1 multi-page vector PDF with distinct artboards',
      formats: ['svg', 'pdf', 'psd'],
    },
    {
      id: 'inkscape',
      name: 'Inkscape',
      mode: 'offline',
      installed: false,
      recommended: e === 'svg',
      description: 'Exports multi-page vector PDF or crisp SVG layers',
      formats: ['svg', 'pdf'],
    },
    {
      id: 'word',
      name: 'Microsoft Word',
      mode: 'offline',
      installed: false,
      recommended: isWordDoc,
      description: 'Exports multi-page DOCX preserving page breaks & orientations',
      formats: ['docx', 'doc', 'odt', 'rtf', 'pdf', 'html', 'txt'],
    },
    {
      id: 'libreoffice',
      name: 'LibreOffice Writer',
      mode: 'offline',
      installed: false,
      recommended: false,
      description: 'Exports multi-page DOCX with explicit section & page breaks',
      formats: ['odt', 'docx', 'rtf', 'pdf', 'html'],
    },
    {
      id: 'wps_writer',
      name: 'WPS Writer',
      mode: 'offline',
      installed: false,
      recommended: false,
      description: 'Exports structured multi-page DOCX for WPS Office',
      formats: ['docx', 'doc', 'rtf', 'pdf'],
    },
    {
      id: 'powerpoint',
      name: 'Microsoft PowerPoint',
      mode: 'offline',
      installed: false,
      recommended: isSlides,
      description: 'Exports multi-slide PPTX (1 original page -> 1 editable slide)',
      formats: ['pptx', 'ppt', 'ppsx', 'odp', 'pdf'],
    },
    {
      id: 'libreoffice_impress',
      name: 'LibreOffice Impress',
      mode: 'offline',
      installed: false,
      recommended: false,
      description: 'Exports multi-slide PPTX mapping each page 1:1 to a slide',
      formats: ['pptx', 'ppt', 'odp', 'pdf'],
    },
    {
      id: 'excel',
      name: 'Microsoft Excel',
      mode: 'offline',
      installed: false,
      recommended: isSheet,
      description: 'Open spreadsheets cleanly in Microsoft Excel',
      formats: ['xlsx', 'csv'],
    },
    {
      id: 'photoshop',
      name: 'Adobe Photoshop',
      mode: 'offline',
      installed: false,
      recommended: isRaster,
      description: 'Exports multi-page PDF / PSD so every page opens as an artboard',
      formats: ['psd', 'psb', 'png', 'jpg', 'svg', 'pdf'],
    },
    {
      id: 'gimp',
      name: 'GIMP',
      mode: 'offline',
      installed: false,
      recommended: false,
      description: 'Exports multi-page PDF / layered raster for page-by-page editing',
      formats: ['psd', 'png', 'jpg', 'pdf', 'svg'],
    },
    {
      id: 'paintnet',
      name: 'Paint.NET',
      mode: 'offline',
      installed: false,
      recommended: false,
      description: 'Exports 300 DPI page-numbered PNG bundle',
      formats: ['png', 'jpg', 'bmp', 'pdf', 'svg'],
    },
    {
      id: 'system_default',
      name: 'Default Windows App',
      mode: 'offline',
      installed: true,
      recommended: false,
      description: 'Open with default OS handler',
      formats: ['*'],
    },
    {
      id: 'vectorpea',
      name: 'Vectorpea',
      mode: 'online',
      installed: true,
      recommended: isVector,
      description: 'Browser vector editor (multi-page PDF, SVG, CDR, AI)',
      url: 'https://www.vectorpea.com/',
      formats: ['svg', 'pdf', 'cdr'],
    },
    {
      id: 'photopea',
      name: 'Photopea',
      mode: 'online',
      installed: true,
      recommended: isRaster || e === 'svg',
      description: 'Browser PSD, multi-page PDF & SVG editor',
      url: 'https://www.photopea.com/',
      formats: ['psd', 'psb', 'svg', 'pdf', 'png', 'jpg'],
    },
    {
      id: 'boxy_svg',
      name: 'Boxy SVG',
      mode: 'online',
      installed: true,
      recommended: e === 'svg',
      description: 'Clean web SVG graphics editor',
      url: 'https://boxy-svg.com/app',
      formats: ['svg'],
    },
    {
      id: 'canva',
      name: 'Canva',
      mode: 'online',
      installed: true,
      recommended: false,
      description: 'Import multi-page PDF, PPTX or DOCX designs',
      url: 'https://www.canva.com/',
      formats: ['pdf', 'svg', 'pptx', 'docx', 'png', 'jpg'],
    },
    {
      id: 'figma',
      name: 'Figma',
      mode: 'online',
      installed: true,
      recommended: e === 'svg',
      description: 'Import multi-page PDF frames or SVG vectors',
      url: 'https://www.figma.com/',
      formats: ['svg', 'png', 'jpg', 'pdf'],
    },
    {
      id: 'google_docs',
      name: 'Google Docs',
      mode: 'online',
      installed: true,
      recommended: isWordDoc,
      description: 'Online multi-page DOCX document editor',
      url: 'https://docs.google.com/document/',
      formats: ['docx', 'doc', 'odt', 'rtf', 'txt', 'html'],
    },
    {
      id: 'google_slides',
      name: 'Google Slides',
      mode: 'online',
      installed: true,
      recommended: isSlides,
      description: 'Online multi-slide presentation editor',
      url: 'https://docs.google.com/presentation/',
      formats: ['pptx', 'ppt', 'odp'],
    },
    {
      id: 'google_sheets',
      name: 'Google Sheets',
      mode: 'online',
      installed: true,
      recommended: isSheet,
      description: 'Online spreadsheet editor',
      url: 'https://docs.google.com/spreadsheets/',
      formats: ['xlsx', 'csv'],
    },
    {
      id: 'office_online',
      name: 'Microsoft 365 Online',
      mode: 'online',
      installed: true,
      recommended: isWordDoc || isSlides || isSheet,
      description: 'Word, PowerPoint & Excel on the web',
      url: 'https://www.office.com/',
      formats: ['docx', 'pptx', 'xlsx', 'pdf'],
    },
  ]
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

  const [openMenuOpen, setOpenMenuOpen] = useState(false)
  const [openTargets, setOpenTargets] = useState<OpenTargetItem[] | null>(null)
  const [launchingAppId, setLaunchingAppId] = useState<string | null>(null)
  const [launchingLabel, setLaunchingLabel] = useState<string | null>(null)
  const [launchFeedback, setLaunchFeedback] = useState<LaunchFeedback | null>(null)
  const [openPageScope, setOpenPageScope] = useState<'all' | 'batch10' | 'current'>('all')
  const [pageJumpDraft, setPageJumpDraft] = useState<string | null>(null)

  const leftPaneRef = useRef<HTMLDivElement | null>(null)
  const rightPaneRef = useRef<HTMLDivElement | null>(null)
  const isSyncingRef = useRef(false)
  const overlayRef = useRef<HTMLDivElement | null>(null)
  const openMenuRef = useRef<HTMLDivElement | null>(null)

  const outExt = (job.output_filename || job.target_format || '').split('.').pop()?.toLowerCase() || ''

  // Fetch available offline & online editors for the converted file format
  useEffect(() => {
    let active = true
    fetchOpenTargets(job.job_id)
      .then((res) => {
        if (!active) return
        if (Array.isArray(res.targets) && res.targets.length > 0) {
          setOpenTargets(res.targets)
        }
      })
      .catch(() => {
        // Fallback targets remain active automatically
      })
    return () => {
      active = false
    }
  }, [job.job_id])

  // Close Open/Edit dropdown on outside click or Escape
  useEffect(() => {
    if (!openMenuOpen) return
    const handleMouseDown = (e: MouseEvent) => {
      if (openMenuRef.current && !openMenuRef.current.contains(e.target as Node)) {
        setOpenMenuOpen(false)
      }
    }
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpenMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', handleMouseDown)
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('mousedown', handleMouseDown)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [openMenuOpen])

  const effectiveTargets = useMemo(
    () => (openTargets && openTargets.length > 0 ? openTargets : getFallbackOpenTargets(outExt)),
    [openTargets, outExt],
  )

  const offlineTargets = useMemo(
    () => effectiveTargets.filter((t) => t.mode === 'offline'),
    [effectiveTargets],
  )
  const onlineTargets = useMemo(
    () => effectiveTargets.filter((t) => t.mode === 'online'),
    [effectiveTargets],
  )

  const originalPages =
    job.original_previews && job.original_previews.length > 0
      ? job.original_previews
      : fallbackOriginalPreviews
  const convertedPages = job.converted_previews || []
  const totalPages = Math.max(originalPages.length, convertedPages.length, 1)
  const safePageIdx = Math.min(pageIdx, totalPages - 1)

  const origUrl = resolveApiUrl(originalPages[safePageIdx])
  const convUrl = resolveApiUrl(convertedPages[safePageIdx])

  const batch10Start = Math.max(1, Math.min(safePageIdx + 1, Math.max(1, totalPages - 9)))
  const batch10End = Math.min(totalPages, batch10Start + 9)
  const effectiveOpenPageRange = useMemo(() => {
    if (totalPages <= 1 || openPageScope === 'all') return undefined
    if (openPageScope === 'current') return String(safePageIdx + 1)
    return `${batch10Start}-${batch10End}`
  }, [totalPages, openPageScope, safePageIdx, batch10Start, batch10End])

  const effectiveOpenCount = useMemo(() => {
    if (totalPages <= 1 || openPageScope === 'all') return totalPages
    if (openPageScope === 'current') return 1
    return batch10End - batch10Start + 1
  }, [totalPages, openPageScope, batch10Start, batch10End])

  // Keyboard ArrowLeft / ArrowRight page stepping
  useEffect(() => {
    if (totalPages <= 1) return
    const handleNavKeys = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
      if (e.key === 'ArrowLeft') setPageIdx((p) => Math.max(0, p - 1))
      if (e.key === 'ArrowRight') setPageIdx((p) => Math.min(totalPages - 1, p + 1))
    }
    window.addEventListener('keydown', handleNavKeys)
    return () => window.removeEventListener('keydown', handleNavKeys)
  }, [totalPages])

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

  const handleSelectOpenTarget = async (item: OpenTargetItem, forceDefault = false) => {
    setLaunchingAppId(item.id)
    setLaunchingLabel(
      `Preparing ${effectiveOpenCount} ${effectiveOpenCount === 1 ? 'page' : 'pages'} for ${item.name}...`,
    )
    setLaunchFeedback(null)

    try {
      const res = await openJobInApp(job.job_id, item.id, forceDefault, effectiveOpenPageRange)
      setOpenMenuOpen(false)

      if (res.mode === 'online' && res.url) {
        window.open(res.url, '_blank', 'noopener,noreferrer')
        setLaunchFeedback({
          kind: 'success',
          text:
            res.message ||
            `Opened ${item.name} in a new tab. Drag or upload your file from Downloads into the editor.`,
          savedPath: res.saved_path,
          url: res.url,
          downloadUrl: res.download_url,
          exportExt: res.export_ext,
          pageCount: res.page_count,
        })
      } else if (res.not_installed || res.launch_failed || !res.launched) {
        setLaunchFeedback({
          kind: 'fallback',
          text:
            res.message ||
            `${item.name} was not detected on this device. Your multi-page file is ready below.`,
          savedPath: res.saved_path || res.path,
          downloadUrl: res.download_url,
          exportExt: res.export_ext,
          pageCount: res.page_count,
          failedAppId: item.id,
          failedAppName: item.name,
        })
      } else {
        setLaunchFeedback({
          kind: 'success',
          text: res.message || `Launched in ${res.app_name || item.name}.`,
          savedPath: res.saved_path || res.path,
          downloadUrl: res.download_url,
          exportExt: res.export_ext,
          pageCount: res.page_count,
        })
      }
    } catch (err) {
      setOpenMenuOpen(false)
      if (item.mode === 'online' && item.url) {
        window.open(item.url, '_blank', 'noopener,noreferrer')
        setLaunchFeedback({
          kind: 'success',
          text: `Opened ${item.name} in a new tab. Use "Download Converted File" to upload your file into the editor.`,
          url: item.url,
        })
      } else {
        setLaunchFeedback({
          kind: 'error',
          text: err instanceof Error ? err.message : `Unable to open in ${item.name}.`,
        })
      }
    } finally {
      setLaunchingAppId(null)
      setLaunchingLabel(null)
    }
  }

  const fidelityScore = job.fidelity_score
  const isHighFidelity = fidelityScore !== null && fidelityScore !== undefined && fidelityScore >= 85
  const warnings = job.warnings || []
  const downloadHref = getJobDownloadUrl(job.job_id, job.download_url)
  const zoomIdx = ZOOM_LEVELS.indexOf(zoom as (typeof ZOOM_LEVELS)[number])

  return (
    <div className="rounded-xl border border-dm-border bg-dm-card flex flex-col">
      {/* Top Result Banner */}
      <div className="px-4 py-3 border-b border-dm-border bg-dm-subtle rounded-t-xl flex flex-wrap items-center justify-between gap-3">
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

          {/* Elapsed Time & 1:1 Multi-Page Integrity Pill */}
          <div className="text-xs text-dm-secondary">
            Elapsed:{' '}
            <span className="font-mono-metric font-medium text-dm-text">
              {formatDurationMs(job.elapsed_ms)}
            </span>
          </div>
          <div className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-[11px] font-medium bg-dm-canvas border border-dm-border text-dm-text">
            <span className="font-mono-metric">{totalPages}</span>
            <span>{totalPages === 1 ? 'Page • 1:1 Layout' : 'Pages • 1:1 Mapped'}</span>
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

          {/* Multi-platform "Open / Edit In ▾" Dropdown */}
          <div ref={openMenuRef} className="relative">
            <button
              type="button"
              aria-haspopup="menu"
              aria-expanded={openMenuOpen}
              disabled={launchingAppId !== null}
              onClick={() => setOpenMenuOpen((prev) => !prev)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-dm-accent/40 bg-dm-tint hover:bg-dm-accent hover:text-white text-dm-accent text-xs font-semibold transition-colors cursor-pointer disabled:opacity-50"
            >
              {launchingAppId !== null ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <ExternalLink className="w-3.5 h-3.5" />
              )}
              <span>
                {launchingAppId ? launchingLabel || 'Preparing...' : 'Open / Edit In'}
              </span>
              <ChevronDown
                className={`w-3.5 h-3.5 transition-transform ${openMenuOpen ? 'rotate-180' : ''}`}
              />
            </button>

            {openMenuOpen && (
              <div
                role="menu"
                className="absolute right-0 top-full mt-1.5 z-40 w-80 sm:w-96 max-h-[460px] overflow-y-auto rounded-xl border border-dm-border bg-dm-card shadow-xl p-2 space-y-2"
              >
                {totalPages > 1 && (
                  <div className="px-2.5 py-2 rounded-lg bg-dm-subtle/80 border border-dm-border space-y-1.5">
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-dm-secondary">
                      Pages to Export & Open
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      <button
                        type="button"
                        onClick={() => setOpenPageScope('all')}
                        className={`px-2 py-1 rounded-md text-[11px] font-medium transition-colors cursor-pointer ${
                          openPageScope === 'all'
                            ? 'bg-dm-accent text-white'
                            : 'bg-dm-card border border-dm-border text-dm-text hover:bg-dm-canvas'
                        }`}
                      >
                        All {totalPages} Pages (1:1)
                      </button>
                      {totalPages > 10 && (
                        <button
                          type="button"
                          onClick={() => setOpenPageScope('batch10')}
                          className={`px-2 py-1 rounded-md text-[11px] font-medium transition-colors cursor-pointer ${
                            openPageScope === 'batch10'
                              ? 'bg-dm-accent text-white'
                              : 'bg-dm-card border border-dm-border text-dm-text hover:bg-dm-canvas'
                          }`}
                        >
                          Fast 10p ({batch10Start}–{batch10End})
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => setOpenPageScope('current')}
                        className={`px-2 py-1 rounded-md text-[11px] font-medium transition-colors cursor-pointer ${
                          openPageScope === 'current'
                            ? 'bg-dm-accent text-white'
                            : 'bg-dm-card border border-dm-border text-dm-text hover:bg-dm-canvas'
                        }`}
                      >
                        Page {safePageIdx + 1} Only
                      </button>
                    </div>
                  </div>
                )}

                {/* Section 1: Offline Desktop Apps */}
                <div>
                  <div className="px-2.5 py-1.5 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-dm-secondary">
                    <Monitor className="w-3 h-3" />
                    <span>Offline Desktop Apps</span>
                  </div>
                  <div className="space-y-0.5">
                    {offlineTargets.map((item) => {
                      const disabled = launchingAppId === item.id
                      return (
                        <button
                          key={item.id}
                          type="button"
                          role="menuitem"
                          disabled={disabled}
                          onClick={() => void handleSelectOpenTarget(item)}
                          className={`w-full text-left px-2.5 py-2 rounded-lg flex items-start justify-between gap-2 transition-colors cursor-pointer ${
                            item.installed
                              ? 'hover:bg-dm-tint/70 text-dm-text'
                              : 'hover:bg-dm-canvas/80 text-dm-secondary'
                          }`}
                        >
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <span className="text-xs font-semibold text-dm-text">{item.name}</span>
                              {item.recommended && item.installed && (
                                <span className="px-1.5 py-0.2 rounded-full text-[10px] font-medium bg-dm-tint text-dm-accent">
                                  Recommended
                                </span>
                              )}
                            </div>
                            <div className="text-[11px] text-dm-secondary truncate mt-0.5">
                              {item.description}
                            </div>
                          </div>

                          <div className="shrink-0 mt-0.5">
                            {launchingAppId === item.id ? (
                              <Loader2 className="w-3.5 h-3.5 text-dm-accent animate-spin" />
                            ) : item.installed ? (
                              <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[10px] font-medium bg-dm-success/15 text-dm-success">
                                <CheckCircle2 className="w-2.5 h-2.5" />
                                Installed
                              </span>
                            ) : (
                              <span className="px-1.5 py-0.5 rounded-full text-[10px] font-medium bg-dm-canvas border border-dm-border text-dm-secondary">
                                Prepare Export
                              </span>
                            )}
                          </div>
                        </button>
                      )
                    })}
                  </div>
                </div>

                <div className="border-t border-dm-border" />

                {/* Section 2: Online Real-Time Editors */}
                <div>
                  <div className="px-2.5 py-1.5 flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-dm-secondary">
                    <Globe className="w-3 h-3" />
                    <span>Online Real-Time Editors</span>
                  </div>
                  <div className="space-y-0.5">
                    {onlineTargets.map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        role="menuitem"
                        disabled={launchingAppId === item.id}
                        onClick={() => void handleSelectOpenTarget(item)}
                        className="w-full text-left px-2.5 py-2 rounded-lg flex items-start justify-between gap-2 hover:bg-dm-tint/70 text-dm-text transition-colors cursor-pointer disabled:opacity-60"
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="text-xs font-semibold">{item.name}</span>
                            {item.recommended && (
                              <span className="px-1.5 py-0.2 rounded-full text-[10px] font-medium bg-dm-tint text-dm-accent">
                                Recommended
                              </span>
                            )}
                          </div>
                          <div className="text-[11px] text-dm-secondary truncate mt-0.5">
                            {item.description}
                          </div>
                        </div>

                        <span className="shrink-0 mt-0.5 inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[10px] font-medium bg-dm-tint text-dm-accent border border-dm-accent/25">
                          {launchingAppId === item.id ? (
                            <Loader2 className="w-2.5 h-2.5 animate-spin" />
                          ) : (
                            <ExternalLink className="w-2.5 h-2.5" />
                          )}
                          <span>Online</span>
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </div>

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

      {/* Non-blocking Export Progress Banner */}
      {launchingLabel && (
        <div className="px-4 py-2 border-b border-dm-border bg-dm-tint/60 text-xs text-dm-accent flex items-center gap-2 font-medium">
          <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
          <span>{launchingLabel}</span>
        </div>
      )}

      {/* Launch Confirmation / App Fallback Modal Banner */}
      {launchFeedback && (
        <div
          className={`px-4 py-2.5 border-b border-dm-border flex flex-wrap items-start justify-between gap-3 text-xs ${
            launchFeedback.kind === 'error'
              ? 'bg-dm-error/10 text-dm-error'
              : launchFeedback.kind === 'fallback'
                ? 'bg-dm-warning/10 text-dm-text'
                : 'bg-dm-success/10 text-dm-text'
          }`}
        >
          <div className="flex items-start gap-2 min-w-0 flex-1">
            <FolderCheck
              className={`w-4 h-4 shrink-0 mt-0.5 ${
                launchFeedback.kind === 'error'
                  ? 'text-dm-error'
                  : launchFeedback.kind === 'fallback'
                    ? 'text-dm-warning'
                    : 'text-dm-success'
              }`}
            />
            <div className="space-y-1 min-w-0">
              <div className="font-medium">{launchFeedback.text}</div>
              {launchFeedback.savedPath && (
                <div className="font-mono-metric text-[11px] text-dm-secondary break-all">
                  Multi-page file path: {launchFeedback.savedPath}
                </div>
              )}
              {launchFeedback.kind === 'fallback' && (
                <div className="flex flex-wrap items-center gap-2 pt-1">
                  {launchFeedback.downloadUrl && (
                    <a
                      href={resolveApiUrl(launchFeedback.downloadUrl)}
                      download
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-dm-accent hover:bg-dm-accent-hover text-white text-[11px] font-semibold transition-colors"
                    >
                      <Download className="w-3 h-3" />
                      <span>
                        Download {launchFeedback.pageCount || 1}-Page .
                        {(launchFeedback.exportExt || 'pdf').toUpperCase()}
                      </span>
                    </a>
                  )}
                  <button
                    type="button"
                    onClick={() =>
                      void handleSelectOpenTarget(
                        {
                          id: launchFeedback.failedAppId || 'system_default',
                          name: 'Default Windows App',
                          mode: 'offline',
                          installed: true,
                          recommended: false,
                          description: '',
                          formats: ['*'],
                        },
                        true,
                      )
                    }
                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border border-dm-border bg-dm-card hover:bg-dm-canvas text-dm-text text-[11px] font-semibold cursor-pointer"
                  >
                    <ExternalLink className="w-3 h-3" />
                    <span>Open with System Default App</span>
                  </button>
                </div>
              )}
            </div>
          </div>
          <button
            type="button"
            onClick={() => setLaunchFeedback(null)}
            className="p-0.5 rounded text-dm-secondary hover:text-dm-text cursor-pointer shrink-0"
            aria-label="Dismiss notification"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {job.output_filename?.toLowerCase().endsWith('.svg') && (
        <div className="px-4 py-2 border-b border-dm-border bg-dm-tint/50 text-[11px] text-dm-text flex items-center gap-2">
          <Sparkles className="w-3.5 h-3.5 text-dm-accent shrink-0" />
          <span>
            <strong>Why does Windows show a browser icon for .svg?</strong> Windows uses your default
            browser icon for <span className="font-mono-metric">.svg</span> files even though it is
            a full vector graphics file. Use <strong>Open / Edit In</strong> above for CorelDRAW,
            Inkscape, Vectorpea, or Photopea — or press{' '}
            <span className="font-mono-metric font-semibold">Ctrl+U</span> (<em>Ungroup All</em>)
            in CorelDRAW to edit layers.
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
          {totalPages > 1 ? (
            <form
              onSubmit={(e) => {
                e.preventDefault()
                const parsed = parseInt(pageJumpDraft ?? '', 10)
                if (!Number.isNaN(parsed)) {
                  setPageIdx(Math.max(0, Math.min(totalPages - 1, parsed - 1)))
                }
                setPageJumpDraft(null)
              }}
              className="inline-flex items-center gap-1 font-mono-metric text-xs text-dm-text px-1"
            >
              <span>Page</span>
              <input
                type="number"
                min={1}
                max={totalPages}
                value={pageJumpDraft ?? String(safePageIdx + 1)}
                onFocus={() => setPageJumpDraft(String(safePageIdx + 1))}
                onChange={(e) => setPageJumpDraft(e.target.value)}
                onBlur={() => {
                  const parsed = parseInt(pageJumpDraft ?? '', 10)
                  if (!Number.isNaN(parsed)) {
                    setPageIdx(Math.max(0, Math.min(totalPages - 1, parsed - 1)))
                  }
                  setPageJumpDraft(null)
                }}
                aria-label="Jump to page"
                className="w-12 px-1.5 py-0.5 text-center rounded border border-dm-border bg-dm-canvas text-dm-text font-mono-metric text-xs focus:outline-none focus:border-dm-accent"
              />
              <span>of {totalPages}</span>
            </form>
          ) : (
            <span className="font-mono-metric text-xs text-dm-text px-2">
              Page {safePageIdx + 1} of {totalPages}
            </span>
          )}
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

      {/* Multi-Page Quick Jump Strip */}
      {totalPages > 1 && (
        <div className="px-4 py-1.5 border-b border-dm-border bg-dm-subtle/60 flex items-center gap-1.5 overflow-x-auto">
          <span className="text-[10px] font-semibold uppercase tracking-wider text-dm-secondary shrink-0 mr-1">
            Pages:
          </span>
          {Array.from({ length: Math.min(totalPages, 24) }).map((_, i) => (
            <button
              key={i}
              type="button"
              onClick={() => setPageIdx(i)}
              className={`px-2 py-0.5 rounded text-[11px] font-mono-metric shrink-0 transition-colors cursor-pointer ${
                safePageIdx === i
                  ? 'bg-dm-accent text-white font-semibold'
                  : 'bg-dm-card border border-dm-border text-dm-secondary hover:text-dm-text'
              }`}
            >
              Pg {i + 1}
            </button>
          ))}
          {totalPages > 24 && safePageIdx >= 24 && (
            <>
              <span className="text-[11px] text-dm-secondary shrink-0 px-1">…</span>
              <button
                type="button"
                onClick={() => setPageIdx(safePageIdx)}
                className="px-2 py-0.5 rounded text-[11px] font-mono-metric shrink-0 bg-dm-accent text-white font-semibold cursor-pointer"
              >
                Pg {safePageIdx + 1}
              </button>
            </>
          )}
          {totalPages > 24 && (
            <span className="text-[11px] text-dm-secondary shrink-0 px-1">+{totalPages - 24} more</span>
          )}
        </div>
      )}

      {/* Preview Viewport */}
      {viewMode === 'side-by-side' ? (
        <div className="grid grid-cols-1 lg:grid-cols-2 divide-y lg:divide-y-0 lg:divide-x divide-dm-border bg-dm-canvas rounded-b-xl overflow-hidden">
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
        <div className="bg-dm-canvas p-5 flex flex-col items-center gap-3 rounded-b-xl overflow-hidden">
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
