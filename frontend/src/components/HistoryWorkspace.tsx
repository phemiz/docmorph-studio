import { useCallback, useEffect, useState } from 'react'
import {
  AlertCircle,
  ArrowRight,
  Clock,
  Download,
  Loader2,
  RefreshCw,
  Trash2,
} from 'lucide-react'
import { deleteHistoryItem, fetchHistory, getJobDownloadUrl } from '../api/client'
import { formatDurationMs, normalizeExt } from '../constants/formats'
import type { HistoryItem } from '../types/api'

function formatTimestamp(ts?: string): string {
  if (!ts) return '—'
  const d = new Date(ts)
  if (Number.isNaN(d.getTime())) return ts
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function HistoryWorkspace() {
  const [items, setItems] = useState<HistoryItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<string | null>(null)

  const loadHistory = useCallback(async (showSpinner = true) => {
    if (showSpinner) setLoading(true)
    setError(null)
    try {
      const data = await fetchHistory()
      setItems(data.items || [])
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load conversion history')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    let active = true
    fetchHistory()
      .then((data) => {
        if (!active) return
        setItems(data.items || [])
        setError(null)
      })
      .catch((err) => {
        if (!active) return
        setError(err instanceof Error ? err.message : 'Unable to load conversion history')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [])

  const handleDelete = async (jobId: string) => {
    setDeletingId(jobId)
    try {
      await deleteHistoryItem(jobId)
      setItems((prev) => prev.filter((item) => item.job_id !== jobId))
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to delete history entry')
    } finally {
      setDeletingId(null)
    }
  }

  return (
    <div className="max-w-6xl mx-auto p-4 xl:p-6 space-y-5">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-base font-semibold text-dm-text">Conversion History</h1>
          <p className="text-xs text-dm-secondary mt-0.5">
            Recent single and batch conversions persisted on the DocMorph engine
          </p>
        </div>

        <button
          type="button"
          onClick={() => void loadHistory()}
          disabled={loading}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-dm-border bg-dm-card hover:bg-dm-subtle text-xs font-medium text-dm-text transition-colors cursor-pointer disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          <span>Refresh</span>
        </button>
      </div>

      {error && (
        <div className="rounded-xl border border-dm-error/40 bg-dm-error/10 p-3.5 flex items-center gap-2.5 text-xs text-dm-error">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {loading && items.length === 0 ? (
        <div className="rounded-xl border border-dm-border bg-dm-card p-12 flex flex-col items-center justify-center gap-2 text-xs text-dm-secondary">
          <Loader2 className="w-6 h-6 text-dm-accent animate-spin" />
          <span>Loading conversion history...</span>
        </div>
      ) : items.length === 0 ? (
        <div className="rounded-xl border border-dm-border bg-dm-card p-12 text-center space-y-2">
          <Clock className="w-8 h-8 mx-auto text-dm-secondary opacity-40" />
          <div className="text-sm font-medium text-dm-text">No conversions recorded yet</div>
          <div className="text-xs text-dm-secondary">
            Convert a document in Single or Batch mode and it will appear here for quick re-download.
          </div>
        </div>
      ) : (
        <div className="rounded-xl border border-dm-border bg-dm-card overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-dm-border bg-dm-subtle text-[11px] font-semibold uppercase tracking-wider text-dm-secondary">
                  <th className="py-3 px-2.5 xl:px-3.5">Document</th>
                  <th className="py-3 px-2 xl:px-3 whitespace-nowrap">Conversion</th>
                  <th className="py-3 px-2 xl:px-3 whitespace-nowrap">Profile</th>
                  <th className="py-3 px-2 xl:px-3 whitespace-nowrap">Fidelity</th>
                  <th className="py-3 px-2 xl:px-3 whitespace-nowrap">Time</th>
                  <th className="py-3 px-2 xl:px-3 whitespace-nowrap">Created</th>
                  <th className="py-3 px-2.5 xl:px-3.5 text-right whitespace-nowrap">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-dm-border text-xs">
                {items.map((item) => {
                  const filename = item.source_filename || item.filename || item.job_id
                  const srcExt = normalizeExt(item.source_ext || item.ext || filename)
                  const dstExt = normalizeExt(item.target_format || '')
                  const score = item.fidelity_score
                  const ts = item.created_at || item.timestamp
                  const isSuccess = item.status === 'done' || item.status === 'completed'

                  return (
                    <tr key={item.job_id} className="hover:bg-dm-subtle/70 transition-colors">
                      <td className="py-3 px-2.5 xl:px-3.5">
                        <div className="font-medium text-dm-text truncate max-w-[140px] xl:max-w-[260px]" title={filename}>
                          {filename}
                        </div>
                        {item.output_filename && (
                          <div className="font-mono-metric text-[11px] text-dm-secondary truncate max-w-[140px] xl:max-w-[260px]">
                            {item.output_filename}
                          </div>
                        )}
                      </td>
                      <td className="py-3 px-2 xl:px-3 whitespace-nowrap">
                        <div className="inline-flex items-center gap-1 font-mono-metric text-[11px] px-1.5 py-0.5 rounded bg-dm-canvas border border-dm-border">
                          <span className="uppercase text-dm-secondary">.{srcExt || 'doc'}</span>
                          <ArrowRight className="w-3 h-3 text-dm-accent" />
                          <span className="uppercase font-semibold text-dm-accent">.{dstExt}</span>
                        </div>
                      </td>
                      <td className="py-3 px-2 xl:px-3 whitespace-nowrap">
                        <span className="px-2 py-0.5 rounded-md bg-dm-canvas border border-dm-border text-[11px] capitalize text-dm-text">
                          {item.mode || 'exact'}
                        </span>
                      </td>
                      <td className="py-3 px-2 xl:px-3 whitespace-nowrap">
                        {score !== null && score !== undefined ? (
                          <span
                            className={`font-mono-metric text-[11px] px-2 py-0.5 rounded-full font-semibold ${
                              score >= 85
                                ? 'bg-dm-success/15 text-dm-success'
                                : 'bg-dm-warning/15 text-dm-warning'
                            }`}
                          >
                            {score.toFixed(1)}%
                          </span>
                        ) : (
                          <span className="font-mono-metric text-dm-secondary">—</span>
                        )}
                      </td>
                      <td className="py-3 px-2 xl:px-3 font-mono-metric text-dm-secondary whitespace-nowrap">
                        {formatDurationMs(item.elapsed_ms)}
                      </td>
                      <td className="py-3 px-2 xl:px-3 text-[11px] text-dm-secondary whitespace-nowrap">
                        {formatTimestamp(ts)}
                      </td>
                      <td className="py-3 px-2.5 xl:px-3.5 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-1">
                          {isSuccess && (
                            <a
                              href={getJobDownloadUrl(item.job_id, item.download_url)}
                              download={item.output_filename || undefined}
                              title="Download converted file"
                              className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-dm-tint text-dm-accent hover:bg-dm-accent hover:text-white text-[11px] font-medium transition-colors"
                            >
                              <Download className="w-3.5 h-3.5" />
                              <span>Download</span>
                            </a>
                          )}
                          <button
                            type="button"
                            disabled={deletingId === item.job_id}
                            onClick={() => void handleDelete(item.job_id)}
                            title="Delete history entry"
                            className="p-1.5 rounded-md border border-dm-border bg-dm-canvas text-dm-secondary hover:text-dm-error transition-colors cursor-pointer disabled:opacity-50"
                          >
                            {deletingId === item.job_id ? (
                              <Loader2 className="w-3.5 h-3.5 animate-spin" />
                            ) : (
                              <Trash2 className="w-3.5 h-3.5" />
                            )}
                          </button>
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  )
}
