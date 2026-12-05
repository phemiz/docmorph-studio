import { Check, Loader2 } from 'lucide-react'

const STAGES = [
  { key: 'parsing', label: 'Parsing' },
  { key: 'extracting_styles', label: 'Extracting Styles' },
  { key: 'reconstructing', label: 'Reconstructing' },
  { key: 'verifying', label: 'Verifying' },
] as const

function normalizeStageIndex(stage?: string, status?: string, progress?: number): number {
  if (status === 'done' || status === 'completed') return STAGES.length
  const s = (stage || '').toLowerCase()
  if (s.includes('verif')) return 3
  if (s.includes('reconstruct')) return 2
  if (s.includes('extract') || s.includes('style')) return 1
  if (s.includes('pars') || s.includes('queue') || s.includes('init')) return 0
  if (typeof progress === 'number') {
    if (progress >= 85) return 3
    if (progress >= 55) return 2
    if (progress >= 25) return 1
  }
  return 0
}

interface ConversionProgressProps {
  stage?: string
  status?: string
  progress?: number
  message?: string
  compact?: boolean
}

export function ConversionProgress({
  stage,
  status,
  progress = 10,
  message,
  compact = false,
}: ConversionProgressProps) {
  const activeIdx = normalizeStageIndex(stage, status, progress)
  const clampedProgress = Math.max(4, Math.min(100, status === 'done' || status === 'completed' ? 100 : progress))

  return (
    <div className={compact ? 'space-y-2' : 'space-y-4'}>
      {/* Progress bar */}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between text-xs">
          <span className="font-medium text-dm-text flex items-center gap-2">
            {status !== 'done' && status !== 'completed' && status !== 'failed' && status !== 'error' && (
              <Loader2 className="w-3.5 h-3.5 text-dm-accent animate-spin" />
            )}
            <span>{message || STAGES[Math.min(activeIdx, STAGES.length - 1)].label}...</span>
          </span>
          <span className="font-mono-metric text-dm-secondary">{Math.round(clampedProgress)}%</span>
        </div>
        <div className="h-2 w-full rounded-full bg-dm-canvas border border-dm-border overflow-hidden">
          <div
            className="h-full bg-dm-accent transition-all duration-300 ease-out rounded-full"
            style={{ width: `${clampedProgress}%` }}
          />
        </div>
      </div>

      {/* Stage steps */}
      <div className={`grid grid-cols-4 gap-2 ${compact ? 'text-[10px]' : 'text-xs'}`}>
        {STAGES.map((step, idx) => {
          const isDone = idx < activeIdx || status === 'done' || status === 'completed'
          const isActive = idx === activeIdx && status !== 'done' && status !== 'completed'
          return (
            <div
              key={step.key}
              className={`flex items-center gap-1.5 px-2.5 py-1.5 rounded-md border transition-colors ${
                isDone
                  ? 'border-dm-success/30 bg-dm-success/10 text-dm-success'
                  : isActive
                    ? 'border-dm-accent/40 bg-dm-tint text-dm-accent font-medium'
                    : 'border-dm-border bg-dm-canvas text-dm-secondary'
              }`}
            >
              <span
                className={`w-4 h-4 rounded-full flex items-center justify-center shrink-0 text-[10px] font-mono-metric ${
                  isDone
                    ? 'bg-dm-success text-white'
                    : isActive
                      ? 'bg-dm-accent text-white'
                      : 'bg-dm-border/60 text-dm-secondary'
                }`}
              >
                {isDone ? <Check className="w-2.5 h-2.5" strokeWidth={3} /> : idx + 1}
              </span>
              <span className="truncate">{step.label}</span>
            </div>
          )
        })}
      </div>
    </div>
  )
}
