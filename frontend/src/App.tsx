import { useCallback, useEffect, useState } from 'react'
import {
  fetchFormats,
  fetchHealth,
  fetchJobStatus,
  fetchSystemFonts,
  inspectDocument,
  startConversion,
} from './api/client'
import { BatchQueueWorkspace } from './components/BatchQueueWorkspace'
import { HistoryWorkspace } from './components/HistoryWorkspace'
import { InspectorSidebar } from './components/InspectorSidebar'
import { SingleDocumentWorkspace } from './components/SingleDocumentWorkspace'
import { TopUtilityBar } from './components/TopUtilityBar'
import {
  DEFAULT_CONVERSION_OPTIONS,
  DEFAULT_FORMATS_RESPONSE,
  detectDirectionLabel,
  getDefaultTarget,
} from './constants/formats'
import type {
  BatchQueueEntry,
  ConversionOptions,
  FidelityProfile,
  FormatsResponse,
  HealthResponse,
  InspectResponse,
  JobStatusResponse,
  StudioMode,
  ThemeMode,
} from './types/api'

const THEME_STORAGE_KEY = 'docmorph-studio-theme'

function getInitialTheme(): ThemeMode {
  try {
    const saved = window.localStorage.getItem(THEME_STORAGE_KEY)
    if (saved === 'midnight' || saved === 'daylight') return saved
  } catch {
    // Ignore storage access errors
  }
  return 'daylight'
}

export function App() {
  const [theme, setTheme] = useState<ThemeMode>(getInitialTheme)
  const [mode, setMode] = useState<StudioMode>('single')
  const [sidebarOpen, setSidebarOpen] = useState(true)

  // Backend metadata & health
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [healthError, setHealthError] = useState(false)
  const [formats, setFormats] = useState<FormatsResponse>(DEFAULT_FORMATS_RESPONSE)
  const [systemFonts, setSystemFonts] = useState<string[]>([])

  // Shared Precision Controls
  const [options, setOptions] = useState<ConversionOptions>(DEFAULT_CONVERSION_OPTIONS)

  // Single Document state
  const [inspect, setInspect] = useState<InspectResponse | null>(null)
  const [inspecting, setInspecting] = useState(false)
  const [inspectError, setInspectError] = useState<string | null>(null)
  const [targetFormat, setTargetFormat] = useState('pdf')
  const [fidelityProfile, setFidelityProfile] = useState<FidelityProfile>('flow')
  const [converting, setConverting] = useState(false)
  const [activeJob, setActiveJob] = useState<JobStatusResponse | null>(null)
  const [convertError, setConvertError] = useState<string | null>(null)

  // Batch Queue state
  const [batchEntries, setBatchEntries] = useState<BatchQueueEntry[]>([])
  const [batchInspectorTarget, setBatchInspectorTarget] = useState<InspectResponse | null>(null)

  // Apply theme attribute & persist
  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme)
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme)
    } catch {
      // Ignore storage access errors
    }
  }, [theme])

  // Poll GET /api/health & load formats/system-fonts once online
  const loadStaticCatalogs = useCallback(async () => {
    try {
      const [fmtRes, fontRes] = await Promise.allSettled([fetchFormats(), fetchSystemFonts()])
      if (fmtRes.status === 'fulfilled' && fmtRes.value.matrix) {
        setFormats(fmtRes.value)
      }
      if (fontRes.status === 'fulfilled' && Array.isArray(fontRes.value.fonts)) {
        setSystemFonts(fontRes.value.fonts)
      }
    } catch {
      // Non-fatal; fallback catalogs remain active
    }
  }, [])

  useEffect(() => {
    let mounted = true
    let catalogsLoaded = false

    const pollHealth = async () => {
      try {
        const res = await fetchHealth()
        if (!mounted) return
        setHealth(res)
        setHealthError(false)
        if (!catalogsLoaded) {
          catalogsLoaded = true
          void loadStaticCatalogs()
        }
      } catch {
        if (!mounted) return
        setHealthError(true)
      }
    }

    void pollHealth()
    const intervalId = window.setInterval(() => {
      void pollHealth()
    }, 10000)

    return () => {
      mounted = false
      window.clearInterval(intervalId)
    }
  }, [loadStaticCatalogs])

  // Poll active single conversion job
  useEffect(() => {
    if (!converting || !activeJob?.job_id) return

    let cancelled = false
    const timer = window.setInterval(async () => {
      try {
        const updated = await fetchJobStatus(activeJob.job_id)
        if (cancelled) return
        setActiveJob(updated)

        if (updated.status === 'done' || updated.status === 'completed') {
          setConverting(false)
        } else if (updated.status === 'failed' || updated.status === 'error') {
          setConverting(false)
          setConvertError(updated.error || updated.message || 'Conversion failed')
        }
      } catch (err) {
        if (cancelled) return
        setConverting(false)
        setConvertError(err instanceof Error ? err.message : 'Lost connection while polling job status')
      }
    }, 550)

    return () => {
      cancelled = true
      window.clearInterval(timer)
    }
  }, [converting, activeJob?.job_id])

  const handleSingleFileSelected = async (file: File) => {
    setInspecting(true)
    setInspectError(null)
    setConvertError(null)
    setActiveJob(null)
    setConverting(false)

    try {
      const res = await inspectDocument(file)
      setInspect(res)
      const nextTarget = getDefaultTarget(res.ext, formats, res.recommended_targets)
      setTargetFormat(nextTarget)
      setFidelityProfile('flow')
      setOptions((prev) => ({
        ...prev,
        font_overrides: {},
        color_overrides: {},
        text_replacements: [],
      }))
    } catch (err) {
      setInspect(null)
      setInspectError(err instanceof Error ? err.message : 'Failed to inspect document')
    } finally {
      setInspecting(false)
    }
  }

  const handleClearSingleDocument = () => {
    setInspect(null)
    setInspectError(null)
    setActiveJob(null)
    setConverting(false)
    setConvertError(null)
    setOptions((prev) => ({
      ...prev,
      font_overrides: {},
      color_overrides: {},
      text_replacements: [],
    }))
  }

  const handleStartSingleConvert = async () => {
    if (!inspect || !targetFormat) return
    setConverting(true)
    setConvertError(null)
    try {
      const started = await startConversion({
        file_id: inspect.file_id,
        target_format: targetFormat,
        mode: fidelityProfile,
        options,
      })
      setActiveJob({
        job_id: started.job_id,
        status: started.status || 'queued',
        stage: 'parsing',
        progress: 8,
        message: 'Queued for processing...',
      })
    } catch (err) {
      setConverting(false)
      setConvertError(err instanceof Error ? err.message : 'Failed to start conversion')
    }
  }

  const activeInspect =
    mode === 'batch' ? batchInspectorTarget || batchEntries.find((e) => e.inspect)?.inspect || null : inspect

  const directionLabel =
    mode === 'single' && inspect
      ? detectDirectionLabel(inspect.ext, targetFormat)
      : mode === 'batch' && batchEntries.length > 0
        ? detectDirectionLabel(
            batchEntries[0].inspect?.ext || batchEntries[0].file.name,
            batchEntries[0].targetFormat,
          )
        : 'Doc <-> PDF'

  return (
    <div className="h-screen flex flex-col bg-dm-canvas text-dm-text overflow-hidden">
      <TopUtilityBar
        mode={mode}
        onModeChange={setMode}
        directionLabel={directionLabel}
        theme={theme}
        onToggleTheme={() => setTheme((t) => (t === 'daylight' ? 'midnight' : 'daylight'))}
        health={health}
        healthError={healthError}
        batchCount={batchEntries.length}
        sidebarOpen={sidebarOpen}
        onToggleSidebar={() => setSidebarOpen((o) => !o)}
      />

      <div className="flex-1 flex min-h-0 overflow-hidden">
        <main className="flex-1 overflow-y-auto min-w-0">
          {mode === 'single' && (
            <SingleDocumentWorkspace
              formats={formats}
              inspect={inspect}
              inspecting={inspecting}
              inspectError={inspectError}
              targetFormat={targetFormat}
              fidelityProfile={fidelityProfile}
              converting={converting}
              activeJob={activeJob}
              convertError={convertError}
              options={options}
              onFileSelected={(file) => void handleSingleFileSelected(file)}
              onClearDocument={handleClearSingleDocument}
              onTargetFormatChange={setTargetFormat}
              onFidelityProfileChange={setFidelityProfile}
              onStartConvert={() => void handleStartSingleConvert()}
            />
          )}

          {mode === 'batch' && (
            <BatchQueueWorkspace
              formats={formats}
              options={options}
              entries={batchEntries}
              onEntriesChange={setBatchEntries}
              onSelectInspectForSidebar={(insp) => setBatchInspectorTarget(insp || null)}
            />
          )}

          {mode === 'history' && <HistoryWorkspace />}
        </main>

        <InspectorSidebar
          open={sidebarOpen}
          inspect={activeInspect}
          systemFonts={systemFonts}
          options={options}
          onChangeOptions={setOptions}
          onResetOptions={() =>
            setOptions({
              ...DEFAULT_CONVERSION_OPTIONS,
              font_overrides: {},
              color_overrides: {},
              text_replacements: [],
            })
          }
        />
      </div>
    </div>
  )
}

export default App
