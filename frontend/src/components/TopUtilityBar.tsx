import {
  Activity,
  ArrowRight,
  Clock,
  FileStack,
  FileText,
  Layers,
  Moon,
  PanelRightClose,
  PanelRightOpen,
  Sun,
} from 'lucide-react'
import type { HealthResponse, StudioMode, ThemeMode } from '../types/api'

interface TopUtilityBarProps {
  mode: StudioMode
  onModeChange: (mode: StudioMode) => void
  directionLabel: string
  theme: ThemeMode
  onToggleTheme: () => void
  health: HealthResponse | null
  healthError: boolean
  batchCount: number
  sidebarOpen: boolean
  onToggleSidebar: () => void
}

export function TopUtilityBar({
  mode,
  onModeChange,
  directionLabel,
  theme,
  onToggleTheme,
  health,
  healthError,
  batchCount,
  sidebarOpen,
  onToggleSidebar,
}: TopUtilityBarProps) {
  const isOnline = Boolean(health && !healthError && health.status !== 'error')
  const engineCount = health?.engines
    ? Object.values(health.engines).filter((v) => v === true || v === 'ok' || v === 'available').length
    : null

  const engineTooltip = health?.engines
    ? Object.entries(health.engines)
        .map(([k, v]) => `${k}: ${String(v)}`)
        .join(' | ')
    : healthError
      ? 'Backend unreachable at /api/health'
      : 'Checking backend engine...'

  return (
    <header className="h-14 shrink-0 border-b border-dm-border bg-dm-card px-3 lg:px-4 flex items-center justify-between gap-2 lg:gap-3 select-none overflow-hidden">
      {/* Left: Brand + Mode Tabs */}
      <div className="flex items-center gap-2.5 lg:gap-4 min-w-0">
        <div className="flex items-center gap-2 shrink-0">
          <div className="w-8 h-8 rounded-lg bg-dm-accent text-white flex items-center justify-center shadow-xs">
            <Layers className="w-4 h-4" strokeWidth={2.2} />
          </div>
          <div className="flex items-baseline gap-2">
            <span className="font-semibold tracking-tight text-sm text-dm-text whitespace-nowrap">
              DocMorph Studio
            </span>
            <span className="hidden xl:inline font-mono-metric text-[11px] text-dm-secondary">
              {health?.version ? `v${health.version}` : 'STUDIO'}
            </span>
          </div>
        </div>

        <nav
          aria-label="Workspace modes"
          className="flex items-center bg-dm-canvas border border-dm-border rounded-lg p-0.5 shrink-0 whitespace-nowrap"
        >
          <button
            type="button"
            onClick={() => onModeChange('single')}
            className={`flex items-center gap-1.5 px-2.5 lg:px-3 py-1.5 rounded-md text-xs font-medium whitespace-nowrap transition-colors cursor-pointer ${
              mode === 'single'
                ? 'bg-dm-card text-dm-text shadow-xs border border-dm-border/60'
                : 'text-dm-secondary hover:text-dm-text'
            }`}
          >
            <FileText className="w-3.5 h-3.5 shrink-0" />
            <span className="hidden lg:inline">Single Document</span>
            <span className="lg:hidden">Single</span>
          </button>

          <button
            type="button"
            onClick={() => onModeChange('batch')}
            className={`flex items-center gap-1.5 px-2.5 lg:px-3 py-1.5 rounded-md text-xs font-medium whitespace-nowrap transition-colors cursor-pointer ${
              mode === 'batch'
                ? 'bg-dm-card text-dm-text shadow-xs border border-dm-border/60'
                : 'text-dm-secondary hover:text-dm-text'
            }`}
          >
            <FileStack className="w-3.5 h-3.5 shrink-0" />
            <span className="hidden lg:inline">Batch Queue</span>
            <span className="lg:hidden">Batch</span>
            {batchCount > 0 && (
              <span className="font-mono-metric text-[10px] px-1.5 py-0.2 rounded-full bg-dm-tint text-dm-accent font-semibold">
                {batchCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => onModeChange('history')}
            className={`flex items-center gap-1.5 px-2.5 lg:px-3 py-1.5 rounded-md text-xs font-medium whitespace-nowrap transition-colors cursor-pointer ${
              mode === 'history'
                ? 'bg-dm-card text-dm-text shadow-xs border border-dm-border/60'
                : 'text-dm-secondary hover:text-dm-text'
            }`}
          >
            <Clock className="w-3.5 h-3.5 shrink-0" />
            <span>History</span>
          </button>
        </nav>
      </div>

      {/* Right: Direction Pill, Backend Health, Theme Toggle, Inspector Toggle */}
      <div className="flex items-center gap-2 shrink-0 whitespace-nowrap">
        {/* Auto-detected Direction Pill */}
        <div
          title="Auto-detected conversion direction"
          className="hidden md:flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-dm-tint border border-dm-accent/25 text-dm-accent text-xs font-medium font-mono-metric shrink-0"
        >
          <span>{directionLabel.split('->')[0]?.trim() || directionLabel}</span>
          {directionLabel.includes('->') && (
            <>
              <ArrowRight className="w-3 h-3" />
              <span>{directionLabel.split('->')[1]?.trim()}</span>
            </>
          )}
        </div>

        {/* Live Backend Engine Status */}
        <div
          title={engineTooltip}
          className="flex items-center gap-1.5 px-2.5 py-1 rounded-full border border-dm-border bg-dm-canvas text-xs shrink-0"
        >
          <span
            className={`w-2 h-2 rounded-full shrink-0 ${
              isOnline ? 'bg-dm-success' : healthError ? 'bg-dm-error' : 'bg-dm-warning animate-pulse'
            }`}
          />
          <Activity className="w-3.5 h-3.5 text-dm-secondary hidden sm:block shrink-0" />
          <span className="text-dm-text font-medium text-xs hidden sm:inline">
            {isOnline ? 'Engine Ready' : healthError ? 'Engine Offline' : 'Connecting'}
          </span>
          {isOnline && engineCount !== null && (
            <span className="font-mono-metric text-[11px] text-dm-secondary hidden xl:inline">
              {engineCount} engines
            </span>
          )}
        </div>

        {/* Theme Toggle */}
        <button
          type="button"
          onClick={onToggleTheme}
          title={theme === 'daylight' ? 'Switch to Midnight Studio' : 'Switch to Daylight Paper'}
          className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border border-dm-border bg-dm-canvas hover:bg-dm-tint/60 text-xs font-medium text-dm-text transition-colors cursor-pointer"
        >
          {theme === 'daylight' ? (
            <>
              <Moon className="w-3.5 h-3.5 text-dm-secondary" />
              <span className="hidden lg:inline">Midnight</span>
            </>
          ) : (
            <>
              <Sun className="w-3.5 h-3.5 text-dm-warning" />
              <span className="hidden lg:inline">Daylight</span>
            </>
          )}
        </button>

        {/* Inspector Sidebar Toggle */}
        <button
          type="button"
          onClick={onToggleSidebar}
          title={sidebarOpen ? 'Collapse Inspector Sidebar' : 'Expand Inspector Sidebar'}
          className="p-1.5 rounded-lg border border-dm-border bg-dm-canvas hover:bg-dm-tint/60 text-dm-secondary hover:text-dm-text transition-colors cursor-pointer"
        >
          {sidebarOpen ? <PanelRightClose className="w-4 h-4" /> : <PanelRightOpen className="w-4 h-4" />}
        </button>
      </div>
    </header>
  )
}
