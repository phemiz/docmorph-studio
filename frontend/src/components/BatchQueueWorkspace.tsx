import { useEffect, useRef, useState } from 'react'
import {
  AlertCircle,
  Archive,
  CheckCircle2,
  Download,
  FileStack,
  Loader2,
  Play,
  ScanLine,
  Trash2,
  UploadCloud,
} from 'lucide-react'
import {
  fetchBatchStatus,
  getBatchDownloadUrl,
  getJobDownloadUrl,
  inspectDocument,
  startBatchConversion,
} from '../api/client'
import {
  ACCEPT_ATTRIBUTE,
  FIDELITY_PROFILES,
  formatBytes,
  formatDurationMs,
  getAllowedTargets,
  getDefaultTarget,
  normalizeExt,
} from '../constants/formats'
import type {
  BatchQueueEntry,
  BatchStatusResponse,
  ConversionOptions,
  FidelityProfile,
  FormatsResponse,
  JobStatusResponse,
} from '../types/api'
import { ConversionProgress } from './ConversionProgress'

interface BatchQueueWorkspaceProps {
  formats: FormatsResponse
  options: ConversionOptions
  entries: BatchQueueEntry[]
  onEntriesChange: React.Dispatch<React.SetStateAction<BatchQueueEntry[]>>
  onSelectInspectForSidebar?: (inspect: BatchQueueEntry['inspect']) => void
}

export function BatchQueueWorkspace({
  formats,
  options,
  entries,
  onEntriesChange,
  onSelectInspectForSidebar,
}: BatchQueueWorkspaceProps) {
  const [dragging, setDragging] = useState(false)
  const [globalFormat, setGlobalFormat] = useState('pdf')
  const [globalMode, setGlobalMode] = useState<FidelityProfile>('exact')
  const [submitting, setSubmitting] = useState(false)
  const [batchStatus, setBatchStatus] = useState<BatchStatusResponse | null>(null)
  const [batchError, setBatchError] = useState<string | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const addFiles = async (fileList: FileList | File[]) => {
    const files = Array.from(fileList)
    if (files.length === 0) return

    setBatchStatus(null)
    setBatchError(null)

    const newEntries: BatchQueueEntry[] = files.map((file) => {
      const ext = normalizeExt(file.name)
      return {
        localId: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        file,
        inspecting: true,
        inspectError: null,
        inspect: null,
        targetFormat: getDefaultTarget(ext, formats),
        mode: 'exact',
      }
    })

    onEntriesChange((prev) => [...prev, ...newEntries])

    // Inspect all added files concurrently
    await Promise.all(
      newEntries.map(async (entry) => {
        try {
          const res = await inspectDocument(entry.file)
          onEntriesChange((prev) =>
            prev.map((item) =>
              item.localId === entry.localId
                ? {
                    ...item,
                    inspecting: false,
                    inspect: res,
                    targetFormat: getDefaultTarget(res.ext, formats, res.recommended_targets),
                    mode: res.is_scanned ? 'ocr' : item.mode,
                  }
                : item,
            ),
          )
        } catch (err) {
          onEntriesChange((prev) =>
            prev.map((item) =>
              item.localId === entry.localId
                ? {
                    ...item,
                    inspecting: false,
                    inspectError: err instanceof Error ? err.message : 'Inspection failed',
                  }
                : item,
            ),
          )
        }
      }),
    )
  }

  // Poll batch status while running
  useEffect(() => {
    if (!batchStatus) return
    const allTerminal =
      batchStatus.status === 'done' ||
      batchStatus.status === 'completed' ||
      batchStatus.status === 'failed' ||
      (batchStatus.jobs.length > 0 &&
        batchStatus.jobs.every((j) => ['done', 'completed', 'failed', 'error'].includes(j.status)))
    if (allTerminal) return

    const timer = window.setInterval(async () => {
      try {
        const updated = await fetchBatchStatus(batchStatus.batch_id)
        setBatchStatus(updated)
      } catch {
        // Ignore transient poll errors
      }
    }, 800)

    return () => window.clearInterval(timer)
  }, [batchStatus])

  const applyFormatToAll = () => {
    onEntriesChange((prev) =>
      prev.map((item) => {
        const ext = item.inspect?.ext || normalizeExt(item.file.name)
        const allowed = getAllowedTargets(ext, formats, item.inspect?.recommended_targets)
        if (allowed.includes(globalFormat)) {
          return { ...item, targetFormat: globalFormat }
        }
        return item
      }),
    )
  }

  const applyModeToAll = (mode: FidelityProfile) => {
    setGlobalMode(mode)
    onEntriesChange((prev) => prev.map((item) => ({ ...item, mode })))
  }

  const handleStartBatch = async () => {
    const readyEntries = entries.filter((e) => e.inspect && !e.inspectError)
    if (readyEntries.length === 0) return

    setSubmitting(true)
    setBatchError(null)
    try {
      const payload = readyEntries.map((e) => ({
        file_id: e.inspect!.file_id,
        target_format: e.targetFormat,
        mode: e.mode,
        options,
      }))
      const started = await startBatchConversion(payload)
      const initialStatus = await fetchBatchStatus(started.batch_id)
      setBatchStatus(initialStatus)
    } catch (err) {
      setBatchError(err instanceof Error ? err.message : 'Batch conversion failed to start')
    } finally {
      setSubmitting(false)
    }
  }

  const readyCount = entries.filter((e) => e.inspect && !e.inspectError).length
  const anyInspecting = entries.some((e) => e.inspecting)
  const batchComplete = Boolean(
    batchStatus &&
      batchStatus.jobs.length > 0 &&
      batchStatus.jobs.every((j) => ['done', 'completed', 'failed', 'error'].includes(j.status)),
  )
  const hasAnyCompletedJob = Boolean(
    batchStatus?.jobs.some((j) => j.status === 'done' || j.status === 'completed'),
  )

  const jobByIndex = (idx: number): JobStatusResponse | undefined => batchStatus?.jobs[idx]

  return (
    <div className="max-w-6xl mx-auto p-6 space-y-5">
      <input
        ref={fileInputRef}
        type="file"
        multiple
        accept={ACCEPT_ATTRIBUTE}
        onChange={(e) => {
          if (e.target.files) void addFiles(e.target.files)
          e.target.value = ''
        }}
        className="hidden"
      />

      {/* Multi-file Dropzone */}
      <div
        onDragOver={(e) => {
          e.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault()
          setDragging(false)
          if (e.dataTransfer.files) void addFiles(e.dataTransfer.files)
        }}
        onClick={() => fileInputRef.current?.click()}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') fileInputRef.current?.click()
        }}
        className={`rounded-xl border-2 border-dashed p-7 text-center transition-all cursor-pointer ${
          dragging
            ? 'border-dm-accent bg-dm-tint/60'
            : 'border-dm-border bg-dm-card hover:border-dm-accent/60 hover:bg-dm-subtle'
        }`}
      >
        <div className="flex flex-col sm:flex-row items-center justify-center gap-4">
          <div className="w-11 h-11 rounded-xl bg-dm-tint text-dm-accent flex items-center justify-center shrink-0">
            <UploadCloud className="w-5 h-5" />
          </div>
          <div className="text-center sm:text-left">
            <div className="text-sm font-semibold text-dm-text">
              Drop multiple mixed documents to queue a batch
            </div>
            <div className="text-xs text-dm-secondary mt-0.5">
              Mix PDF, Word, Markdown, HTML, CSV, PPTX, XLSX, and EPUB files — configure per-file targets or apply one format to all.
            </div>
          </div>
        </div>
      </div>

      {/* Quick Global Bar */}
      {entries.length > 0 && (
        <div className="rounded-xl border border-dm-border bg-dm-card p-3.5 flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-3">
            {/* Apply format to all */}
            <div className="flex items-center gap-1.5">
              <span className="text-xs text-dm-secondary">Target all:</span>
              <select
                value={globalFormat}
                onChange={(e) => setGlobalFormat(e.target.value)}
                aria-label="Global target format"
                className="px-2.5 py-1.5 rounded-lg border border-dm-border bg-dm-canvas text-xs font-mono-metric text-dm-text uppercase focus:outline-none focus:border-dm-accent cursor-pointer"
              >
                {(formats.outputs || ['pdf', 'docx', 'html', 'odt', 'rtf', 'md', 'txt']).map((fmt) => (
                  <option key={fmt} value={fmt}>
                    .{fmt}
                  </option>
                ))}
              </select>
              <button
                type="button"
                onClick={applyFormatToAll}
                className="px-2.5 py-1.5 rounded-lg border border-dm-border bg-dm-canvas hover:bg-dm-tint text-xs font-medium text-dm-text transition-colors cursor-pointer"
              >
                Apply to all
              </button>
            </div>

            {/* Global Fidelity Profile */}
            <div className="flex items-center gap-1.5">
              <span className="text-xs text-dm-secondary">Profile:</span>
              <select
                value={globalMode}
                onChange={(e) => applyModeToAll(e.target.value as FidelityProfile)}
                aria-label="Global fidelity profile"
                className="px-2.5 py-1.5 rounded-lg border border-dm-border bg-dm-canvas text-xs text-dm-text focus:outline-none focus:border-dm-accent cursor-pointer"
              >
                {FIDELITY_PROFILES.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.title}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                onEntriesChange([])
                setBatchStatus(null)
                setBatchError(null)
              }}
              className="px-3 py-1.5 rounded-lg border border-dm-border bg-dm-canvas hover:text-dm-error text-xs font-medium text-dm-secondary transition-colors cursor-pointer"
            >
              Clear Queue
            </button>

            {batchStatus && hasAnyCompletedJob && (
              <a
                href={getBatchDownloadUrl(batchStatus.batch_id)}
                download={`docmorph-batch-${batchStatus.batch_id}.zip`}
                className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-dm-success text-white text-xs font-semibold hover:opacity-90 transition-opacity"
              >
                <Archive className="w-3.5 h-3.5" />
                <span>Download All (.zip)</span>
              </a>
            )}

            <button
              type="button"
              disabled={readyCount === 0 || anyInspecting || submitting || (Boolean(batchStatus) && !batchComplete)}
              onClick={handleStartBatch}
              className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-lg bg-dm-accent hover:bg-dm-accent-hover text-white text-xs font-semibold transition-colors cursor-pointer disabled:opacity-50"
            >
              {submitting ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Play className="w-3.5 h-3.5" />
              )}
              <span>Convert Batch ({readyCount})</span>
            </button>
          </div>
        </div>
      )}

      {batchError && (
        <div className="rounded-xl border border-dm-error/40 bg-dm-error/10 p-3.5 flex items-center gap-2.5 text-xs text-dm-error">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{batchError}</span>
        </div>
      )}

      {/* Queue List */}
      {entries.length === 0 ? (
        <div className="rounded-xl border border-dm-border bg-dm-card p-10 text-center text-xs text-dm-secondary">
          <FileStack className="w-8 h-8 mx-auto mb-2 opacity-40" />
          No files in batch queue yet.
        </div>
      ) : (
        <div className="space-y-3">
          {entries.map((entry, idx) => {
            const ext = entry.inspect?.ext || normalizeExt(entry.file.name)
            const allowed = getAllowedTargets(ext, formats, entry.inspect?.recommended_targets)
            const job = jobByIndex(idx)
            const isJobDone = job && (job.status === 'done' || job.status === 'completed')
            const isJobFailed = job && (job.status === 'failed' || job.status === 'error')

            return (
              <div
                key={entry.localId}
                onClick={() => entry.inspect && onSelectInspectForSidebar?.(entry.inspect)}
                className="rounded-xl border border-dm-border bg-dm-card p-4 space-y-3 transition-colors hover:border-dm-accent/40"
              >
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex items-center gap-3 min-w-0">
                    <div className="w-9 h-9 rounded-lg bg-dm-tint text-dm-accent flex items-center justify-center shrink-0">
                      <span className="font-mono-metric text-[11px] font-bold uppercase">
                        .{normalizeExt(ext)}
                      </span>
                    </div>
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-semibold text-dm-text truncate max-w-xs sm:max-w-md">
                          {entry.file.name}
                        </span>
                        {entry.inspect?.is_scanned && (
                          <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[10px] font-medium bg-dm-warning/15 text-dm-warning">
                            <ScanLine className="w-2.5 h-2.5" />
                            Scanned
                          </span>
                        )}
                      </div>
                      <div className="flex items-center gap-2 text-[11px] text-dm-secondary mt-0.5 font-mono-metric">
                        <span>{formatBytes(entry.file.size)}</span>
                        {entry.inspect && <span>• {entry.inspect.page_count}p</span>}
                        {entry.inspecting && (
                          <span className="text-dm-accent inline-flex items-center gap-1">
                            <Loader2 className="w-3 h-3 animate-spin" /> Inspecting...
                          </span>
                        )}
                        {entry.inspectError && (
                          <span className="text-dm-error">• {entry.inspectError}</span>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Per-file target & profile selectors */}
                  <div className="flex items-center gap-2">
                    <select
                      value={entry.targetFormat}
                      disabled={Boolean(batchStatus) || entry.inspecting}
                      onChange={(e) => {
                        const val = e.target.value
                        onEntriesChange((prev) =>
                          prev.map((item) =>
                            item.localId === entry.localId ? { ...item, targetFormat: val } : item,
                          ),
                        )
                      }}
                      aria-label={`Target format for ${entry.file.name}`}
                      className="px-2.5 py-1.5 rounded-lg border border-dm-border bg-dm-canvas text-xs font-mono-metric uppercase text-dm-text focus:outline-none focus:border-dm-accent cursor-pointer disabled:opacity-50"
                    >
                      {allowed.map((fmt) => (
                        <option key={fmt} value={fmt}>
                          → .{fmt}
                        </option>
                      ))}
                    </select>

                    <select
                      value={entry.mode}
                      disabled={Boolean(batchStatus) || entry.inspecting}
                      onChange={(e) => {
                        const val = e.target.value as FidelityProfile
                        onEntriesChange((prev) =>
                          prev.map((item) =>
                            item.localId === entry.localId ? { ...item, mode: val } : item,
                          ),
                        )
                      }}
                      aria-label={`Fidelity profile for ${entry.file.name}`}
                      className="px-2.5 py-1.5 rounded-lg border border-dm-border bg-dm-canvas text-xs text-dm-text focus:outline-none focus:border-dm-accent cursor-pointer disabled:opacity-50"
                    >
                      {FIDELITY_PROFILES.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.title}
                        </option>
                      ))}
                    </select>

                    {isJobDone && job && (
                      <div className="flex items-center gap-2">
                        {job.fidelity_score !== null && job.fidelity_score !== undefined && (
                          <span
                            className={`font-mono-metric text-[11px] px-2 py-1 rounded-full font-semibold ${
                              job.fidelity_score >= 85
                                ? 'bg-dm-success/15 text-dm-success'
                                : 'bg-dm-warning/15 text-dm-warning'
                            }`}
                          >
                            {job.fidelity_score.toFixed(1)}%
                          </span>
                        )}
                        <a
                          href={getJobDownloadUrl(job.job_id, job.download_url)}
                          download={job.output_filename || undefined}
                          className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-dm-tint text-dm-accent hover:bg-dm-accent hover:text-white text-xs font-medium transition-colors"
                        >
                          <Download className="w-3.5 h-3.5" />
                          <span>Save</span>
                        </a>
                      </div>
                    )}

                    {!batchStatus && (
                      <button
                        type="button"
                        onClick={(ev) => {
                          ev.stopPropagation()
                          onEntriesChange((prev) => prev.filter((item) => item.localId !== entry.localId))
                        }}
                        className="p-1.5 rounded-lg border border-dm-border bg-dm-canvas text-dm-secondary hover:text-dm-error cursor-pointer"
                        title="Remove from queue"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>
                </div>

                {/* Per-file Progress Timeline */}
                {job && !isJobDone && !isJobFailed && (
                  <ConversionProgress
                    compact
                    stage={job.stage}
                    status={job.status}
                    progress={job.progress}
                    message={job.message}
                  />
                )}

                {isJobDone && job && (
                  <div className="flex items-center justify-between text-[11px] text-dm-success bg-dm-success/8 border border-dm-success/20 rounded-lg px-3 py-1.5">
                    <span className="inline-flex items-center gap-1.5 font-medium">
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      <span>Completed: {job.output_filename || `.${entry.targetFormat}`}</span>
                    </span>
                    <span className="font-mono-metric">{formatDurationMs(job.elapsed_ms)}</span>
                  </div>
                )}

                {isJobFailed && job && (
                  <div className="flex items-center gap-2 text-xs text-dm-error bg-dm-error/10 border border-dm-error/30 rounded-lg px-3 py-2">
                    <AlertCircle className="w-4 h-4 shrink-0" />
                    <span>{job.error || job.message || 'Conversion failed'}</span>
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}
