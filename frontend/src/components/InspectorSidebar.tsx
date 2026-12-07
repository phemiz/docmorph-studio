import { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  FileDown,
  Palette,
  Plus,
  Replace,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Type,
  Wand2,
} from 'lucide-react'
import { downloadExtractedPagesPdf } from '../api/client'
import type {
  ConversionOptions,
  DetectedFont,
  ImageDpi,
  InspectResponse,
  OcrLanguage,
  PdfTextTheme,
  TextReplacementItem,
} from '../types/api'

interface InspectorSidebarProps {
  open: boolean
  inspect: InspectResponse | null
  systemFonts: string[]
  options: ConversionOptions
  onChangeOptions: (next: ConversionOptions) => void
  onResetOptions: () => void
}

interface FontOverridePickerProps {
  font: DetectedFont
  value: string
  systemFonts: string[]
  onChange: (selectedFont: string) => void
}

function FontOverridePicker({ font, value, systemFonts, onChange }: FontOverridePickerProps) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const containerRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (!open) return
    const handleClickOutside = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', handleClickOutside)
    return () => document.removeEventListener('mousedown', handleClickOutside)
  }, [open])

  const filteredFonts = useMemo(() => {
    const q = query.trim().toLowerCase()
    const base = systemFonts.length > 0 ? systemFonts : ['Arial', 'Calibri', 'Georgia', 'Times New Roman', 'Verdana']
    if (!q) return base.slice(0, 120)
    return base.filter((f) => f.toLowerCase().includes(q)).slice(0, 120)
  }, [query, systemFonts])

  const displayLabel = value
    ? value
    : font.installed
      ? 'Keep Original'
      : `Auto (${font.suggested_fallback || 'System Fallback'})`

  return (
    <div ref={containerRef} className="relative mt-2">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        className="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-md border border-dm-border bg-dm-canvas hover:border-dm-accent/50 text-xs text-dm-text transition-colors cursor-pointer"
      >
        <span className="truncate">{displayLabel}</span>
        <ChevronDown className="w-3.5 h-3.5 text-dm-secondary shrink-0" />
      </button>

      {open && (
        <div className="absolute left-0 right-0 z-30 mt-1 rounded-lg border border-dm-border bg-dm-card shadow-lg overflow-hidden">
          <div className="p-1.5 border-b border-dm-border flex items-center gap-1.5 bg-dm-canvas">
            <Search className="w-3.5 h-3.5 text-dm-secondary shrink-0" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search system fonts..."
              autoFocus
              className="w-full bg-transparent text-xs text-dm-text placeholder:text-dm-secondary focus:outline-none"
            />
          </div>
          <div className="max-h-44 overflow-y-auto py-1">
            <button
              type="button"
              onClick={() => {
                onChange('')
                setOpen(false)
                setQuery('')
              }}
              className="w-full px-2.5 py-1.5 text-left text-xs hover:bg-dm-tint flex items-center justify-between text-dm-text cursor-pointer"
            >
              <span>{font.installed ? 'Keep Original' : `Auto (${font.suggested_fallback || 'Fallback'})`}</span>
              {!value && <Check className="w-3.5 h-3.5 text-dm-accent" />}
            </button>
            {font.suggested_fallback && (
              <button
                type="button"
                onClick={() => {
                  onChange(font.suggested_fallback || '')
                  setOpen(false)
                  setQuery('')
                }}
                className="w-full px-2.5 py-1.5 text-left text-xs hover:bg-dm-tint flex items-center justify-between text-dm-accent cursor-pointer"
              >
                <span>Suggested: {font.suggested_fallback}</span>
                {value === font.suggested_fallback && <Check className="w-3.5 h-3.5 text-dm-accent" />}
              </button>
            )}
            <div className="my-1 border-t border-dm-border" />
            {filteredFonts.length === 0 ? (
              <div className="px-2.5 py-2 text-[11px] text-dm-secondary">No matching fonts</div>
            ) : (
              filteredFonts.map((sysFont) => (
                <button
                  key={sysFont}
                  type="button"
                  onClick={() => {
                    onChange(sysFont)
                    setOpen(false)
                    setQuery('')
                  }}
                  className="w-full px-2.5 py-1.5 text-left text-xs hover:bg-dm-tint flex items-center justify-between text-dm-text cursor-pointer"
                >
                  <span className="truncate">{sysFont}</span>
                  {value === sysFont && <Check className="w-3.5 h-3.5 text-dm-accent shrink-0" />}
                </button>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  )
}

function ColorSwatchList({
  title,
  colors,
  colorOverrides,
  onOverrideColor,
}: {
  title: string
  colors: string[]
  colorOverrides: Record<string, string>
  onOverrideColor: (srcHex: string, nextHex: string) => void
}) {
  if (!colors || colors.length === 0) return null
  return (
    <div>
      <div className="text-[11px] font-medium text-dm-secondary mb-1.5 flex items-center justify-between">
        <span>{title}</span>
        <span className="text-[10px] text-dm-secondary/80">Click swatch to recolor</span>
      </div>
      <div className="flex flex-wrap gap-1.5">
        {colors.slice(0, 12).map((hex) => {
          const norm = hex.toUpperCase()
          const mapped = colorOverrides[norm] || colorOverrides[hex]
          const displayHex = (mapped || norm).toUpperCase()
          return (
            <div
              key={`${title}-${norm}`}
              className={`relative flex items-center gap-1.5 px-2 py-1 rounded-md border bg-dm-canvas transition-colors ${
                mapped ? 'border-dm-accent' : 'border-dm-border'
              }`}
            >
              <label
                className="relative cursor-pointer flex items-center gap-1.5"
                title={mapped ? `Remapped ${norm} -> ${displayHex}` : `Click to replace ${norm}`}
              >
                <span
                  className="w-3.5 h-3.5 rounded-xs border border-dm-border shrink-0"
                  style={{ backgroundColor: displayHex }}
                />
                <input
                  type="color"
                  value={displayHex.length === 7 ? displayHex : '#000000'}
                  onChange={(e) => onOverrideColor(norm, e.target.value.toUpperCase())}
                  className="sr-only"
                  aria-label={`Recolor ${norm}`}
                />
                <span className="font-mono-metric text-[11px] text-dm-text">{displayHex}</span>
              </label>
              {mapped && (
                <button
                  type="button"
                  onClick={() => onOverrideColor(norm, '')}
                  title={`Reset ${norm}`}
                  className="text-[10px] text-dm-accent hover:text-dm-text cursor-pointer"
                >
                  ×
                </button>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}

function ToggleRow({
  label,
  hint,
  checked,
  onChange,
}: {
  label: string
  hint?: string
  checked: boolean
  onChange: (val: boolean) => void
}) {
  return (
    <label className="flex items-start justify-between gap-3 py-1.5 cursor-pointer select-none">
      <div className="min-w-0">
        <div className="text-xs font-medium text-dm-text">{label}</div>
        {hint && <div className="text-[11px] text-dm-secondary mt-0.5 leading-snug">{hint}</div>}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        onClick={() => onChange(!checked)}
        className={`relative inline-flex h-5 w-9 shrink-0 rounded-full border transition-colors cursor-pointer ${
          checked ? 'bg-dm-accent border-dm-accent' : 'bg-dm-canvas border-dm-border'
        }`}
      >
        <span
          className={`inline-block h-3.5 w-3.5 rounded-full bg-white shadow-xs transition-transform mt-0.5 ${
            checked ? 'translate-x-4.5' : 'translate-x-0.5'
          }`}
        />
      </button>
    </label>
  )
}

export function InspectorSidebar({
  open,
  inspect,
  systemFonts,
  options,
  onChangeOptions,
  onResetOptions,
}: InspectorSidebarProps) {
  const [extractingPages, setExtractingPages] = useState(false)
  const [findDraft, setFindDraft] = useState('')
  const [replaceDraft, setReplaceDraft] = useState('')

  if (!open) return null

  const fingerprint = inspect?.fingerprint
  const colorOverrides = options.color_overrides || {}
  const textReplacements = options.text_replacements || []

  const updateOption = <K extends keyof ConversionOptions>(key: K, value: ConversionOptions[K]) => {
    onChangeOptions({ ...options, [key]: value })
  }

  const handleFontOverride = (fontName: string, overrideValue: string) => {
    const nextOverrides = { ...options.font_overrides }
    if (!overrideValue) {
      delete nextOverrides[fontName]
    } else {
      nextOverrides[fontName] = overrideValue
    }
    updateOption('font_overrides', nextOverrides)
  }

  const handleColorOverride = (srcHex: string, nextHex: string) => {
    const next = { ...colorOverrides }
    if (!nextHex || nextHex.toUpperCase() === srcHex.toUpperCase()) {
      delete next[srcHex]
    } else {
      next[srcHex] = nextHex.toUpperCase()
    }
    updateOption('color_overrides', next)
  }

  const handleAddReplacement = () => {
    const f = findDraft.trim()
    if (!f) return
    const next: TextReplacementItem[] = [
      ...textReplacements.filter((r) => r.find !== f),
      { find: f, replace: replaceDraft },
    ]
    updateOption('text_replacements', next)
    setFindDraft('')
    setReplaceDraft('')
  }

  const handleRemoveReplacement = (findStr: string) => {
    updateOption(
      'text_replacements',
      textReplacements.filter((r) => r.find !== findStr),
    )
  }

  const handleExtractPagesPdf = async () => {
    if (!inspect) return
    setExtractingPages(true)
    try {
      const stem = inspect.filename.replace(/\.[^/.]+$/, '') || 'document'
      await downloadExtractedPagesPdf(inspect.file_id, options.page_range || '', `${stem}_pages.pdf`)
    } catch {
      // Ignore transient errors cleanly
    } finally {
      setExtractingPages(false)
    }
  }

  const applyWorkflowPreset = (preset: 'print' | 'office' | 'fast') => {
    if (preset === 'print') {
      onChangeOptions({ ...options, preserve_background: true, embed_fonts: true, auto_ocr: true, dpi: 600 })
    } else if (preset === 'office') {
      onChangeOptions({ ...options, preserve_background: true, embed_fonts: true, auto_ocr: true, dpi: 300 })
    } else {
      onChangeOptions({ ...options, preserve_background: true, embed_fonts: false, auto_ocr: true, dpi: 150 })
    }
  }

  return (
    <aside className="w-80 shrink-0 border-l border-dm-border bg-dm-card flex flex-col h-full overflow-y-auto">
      {/* Sidebar Header */}
      <div className="px-4 py-3 border-b border-dm-border flex items-center justify-between sticky top-0 bg-dm-card z-10">
        <div className="flex items-center gap-2">
          <SlidersHorizontal className="w-4 h-4 text-dm-accent" />
          <h2 className="text-xs font-semibold uppercase tracking-wider text-dm-text">
            Studio Inspector
          </h2>
        </div>
        <button
          type="button"
          onClick={onResetOptions}
          title="Reset precision controls"
          className="flex items-center gap-1 text-[11px] text-dm-secondary hover:text-dm-text transition-colors cursor-pointer"
        >
          <RotateCcw className="w-3 h-3" />
          <span>Reset</span>
        </button>
      </div>

      {/* Section 1: Detected Format Fingerprint */}
      <div className="p-4 border-b border-dm-border space-y-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-1.5">
            <Sparkles className="w-3.5 h-3.5 text-dm-accent" />
            <h3 className="text-xs font-semibold text-dm-text">Detected Format Fingerprint</h3>
          </div>
          {inspect && (
            <span className="font-mono-metric text-[11px] text-dm-secondary">
              .{inspect.ext.replace(/^\./, '')}
            </span>
          )}
        </div>

        {!fingerprint ? (
          <div className="rounded-lg border border-dashed border-dm-border bg-dm-canvas p-3.5 text-xs text-dm-secondary leading-relaxed">
            Drop or select a document to inspect embedded font families, metric sizes, color swatches, and page background signatures.
          </div>
        ) : (
          <div className="space-y-4">
            {/* Detected Fonts */}
            <div>
              <div className="flex items-center justify-between mb-2">
                <span className="flex items-center gap-1.5 text-[11px] font-medium text-dm-secondary">
                  <Type className="w-3.5 h-3.5" />
                  <span>Detected Fonts ({fingerprint.fonts.length})</span>
                </span>
              </div>

              {fingerprint.fonts.length === 0 ? (
                <div className="text-xs text-dm-secondary bg-dm-canvas border border-dm-border rounded-md p-2.5">
                  No embedded vector fonts detected{inspect.is_scanned ? ' (scanned raster document)' : ''}.
                </div>
              ) : (
                <div className="space-y-2.5">
                  {fingerprint.fonts.map((font) => (
                    <div
                      key={font.name}
                      className="rounded-lg border border-dm-border bg-dm-subtle p-2.5"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0 flex-1">
                          <div className="text-xs font-semibold text-dm-text truncate" title={font.name}>
                            {font.name}
                          </div>
                          <div className="flex flex-wrap items-center gap-1.5 mt-1">
                            {font.styles &&
                              font.styles.map((style) => (
                                <span
                                  key={style}
                                  className="text-[10px] px-1.5 py-0.5 rounded bg-dm-card border border-dm-border text-dm-secondary"
                                >
                                  {style}
                                </span>
                              ))}
                            {font.sizes_pt && font.sizes_pt.length > 0 && (
                              <span className="font-mono-metric text-[10px] text-dm-secondary break-words">
                                {font.sizes_pt
                                  .slice(0, 4)
                                  .map((s) => `${s}pt`)
                                  .join(', ')}
                                {font.sizes_pt.length > 4 ? '…' : ''}
                              </span>
                            )}
                          </div>
                        </div>

                        {font.installed ? (
                          <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[10px] font-medium bg-dm-success/15 text-dm-success shrink-0">
                            <CheckCircle2 className="w-3 h-3" />
                            Installed
                          </span>
                        ) : (
                          <span
                            title={
                              font.suggested_fallback
                                ? `Suggested fallback: ${font.suggested_fallback}`
                                : 'Font missing on system'
                            }
                            className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[10px] font-medium bg-dm-warning/15 text-dm-warning shrink-0"
                          >
                            <AlertTriangle className="w-3 h-3" />
                            Fallback
                          </span>
                        )}
                      </div>

                      <FontOverridePicker
                        font={font}
                        value={options.font_overrides[font.name] || ''}
                        systemFonts={systemFonts}
                        onChange={(selected) => handleFontOverride(font.name, selected)}
                      />
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Color Swatches */}
            <div className="space-y-2.5 pt-1">
              <div className="flex items-center gap-1.5 text-[11px] font-medium text-dm-secondary">
                <Palette className="w-3.5 h-3.5" />
                <span>Detected Palette</span>
              </div>

              {fingerprint.page_background_color && (
                <div>
                  <div className="text-[11px] font-medium text-dm-secondary mb-1.5">Page Background</div>
                  {(() => {
                    const bgNorm = fingerprint.page_background_color.toUpperCase()
                    const mappedBg = (colorOverrides[bgNorm] || bgNorm).toUpperCase()
                    return (
                      <div className="inline-flex items-center gap-2 px-2.5 py-1 rounded-md border border-dm-border bg-dm-canvas">
                        <label className="flex items-center gap-2 cursor-pointer" title="Click to recolor page background">
                          <span
                            className="w-3.5 h-3.5 rounded-xs border border-dm-border"
                            style={{ backgroundColor: mappedBg }}
                          />
                          <input
                            type="color"
                            value={mappedBg.length === 7 ? mappedBg : '#FFFFFF'}
                            onChange={(e) => handleColorOverride(bgNorm, e.target.value.toUpperCase())}
                            className="sr-only"
                          />
                          <span className="font-mono-metric text-xs text-dm-text">{mappedBg}</span>
                        </label>
                        {colorOverrides[bgNorm] && (
                          <button
                            type="button"
                            onClick={() => handleColorOverride(bgNorm, '')}
                            className="text-xs text-dm-accent cursor-pointer"
                            title="Reset background color"
                          >
                            ×
                          </button>
                        )}
                      </div>
                    )
                  })()}
                </div>
              )}

              <ColorSwatchList
                title="Text Colors"
                colors={fingerprint.text_colors}
                colorOverrides={colorOverrides}
                onOverrideColor={handleColorOverride}
              />
              <ColorSwatchList
                title="Fill & Highlight Colors"
                colors={fingerprint.background_colors}
                colorOverrides={colorOverrides}
                onOverrideColor={handleColorOverride}
              />

              {!fingerprint.page_background_color &&
                fingerprint.text_colors.length === 0 &&
                fingerprint.background_colors.length === 0 && (
                  <div className="text-xs text-dm-secondary">Standard monochrome palette detected.</div>
                )}
            </div>
          </div>
        )}
      </div>

      {/* Section 2: Precision Controls */}
      <div className="p-4 space-y-4">
        <div className="flex items-center justify-between">
          <h3 className="text-xs font-semibold text-dm-text">Precision Controls</h3>
          <span className="inline-flex items-center gap-1 text-[10px] text-dm-accent font-medium">
            <Wand2 className="w-3 h-3" />
            Pro Studio
          </span>
        </div>

        {/* Quick Export Presets */}
        <div className="grid grid-cols-3 gap-1.5">
          <button
            type="button"
            onClick={() => applyWorkflowPreset('print')}
            className="px-2 py-1.5 rounded-md border border-dm-border bg-dm-canvas hover:border-dm-accent text-[11px] font-medium text-dm-text cursor-pointer transition-colors"
            title="600 DPI Print / Design Master"
          >
            Print 600
          </button>
          <button
            type="button"
            onClick={() => applyWorkflowPreset('office')}
            className="px-2 py-1.5 rounded-md border border-dm-border bg-dm-canvas hover:border-dm-accent text-[11px] font-medium text-dm-text cursor-pointer transition-colors"
            title="Balanced 300 DPI Editable Flow"
          >
            Office 300
          </button>
          <button
            type="button"
            onClick={() => applyWorkflowPreset('fast')}
            className="px-2 py-1.5 rounded-md border border-dm-border bg-dm-canvas hover:border-dm-accent text-[11px] font-medium text-dm-text cursor-pointer transition-colors"
            title="Compact 150 DPI Web Share"
          >
            Web Fast
          </button>
        </div>

        {/* Live Find & Replace Rules */}
        <div className="rounded-lg border border-dm-border bg-dm-subtle p-2.5 space-y-2">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5 text-[11px] font-semibold text-dm-text">
              <Replace className="w-3.5 h-3.5 text-dm-accent" />
              <span>Live Find &amp; Replace</span>
            </span>
            {textReplacements.length > 0 && (
              <span className="font-mono-metric text-[10px] px-1.5 py-0.5 rounded bg-dm-tint text-dm-accent">
                {textReplacements.length} active
              </span>
            )}
          </div>
          <div className="grid grid-cols-1 gap-1.5">
            <input
              type="text"
              value={findDraft}
              onChange={(e) => setFindDraft(e.target.value)}
              placeholder="Find text or [PLACEHOLDER]"
              className="w-full px-2 py-1 rounded border border-dm-border bg-dm-canvas text-[11px] text-dm-text placeholder:text-dm-secondary focus:outline-none focus:border-dm-accent"
            />
            <div className="flex gap-1.5">
              <input
                type="text"
                value={replaceDraft}
                onChange={(e) => setReplaceDraft(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && handleAddReplacement()}
                placeholder="Replace with..."
                className="flex-1 min-w-0 px-2 py-1 rounded border border-dm-border bg-dm-canvas text-[11px] text-dm-text placeholder:text-dm-secondary focus:outline-none focus:border-dm-accent"
              />
              <button
                type="button"
                onClick={handleAddReplacement}
                disabled={!findDraft.trim()}
                className="inline-flex items-center gap-1 px-2 py-1 rounded bg-dm-accent text-white text-[11px] font-medium disabled:opacity-40 cursor-pointer"
              >
                <Plus className="w-3 h-3" />
                Add
              </button>
            </div>
          </div>
          {textReplacements.length > 0 && (
            <div className="space-y-1 max-h-24 overflow-y-auto pt-1">
              {textReplacements.map((rule) => (
                <div
                  key={rule.find}
                  className="flex items-center justify-between gap-1.5 px-2 py-1 rounded bg-dm-canvas border border-dm-border text-[11px]"
                >
                  <span className="truncate text-dm-text">
                    <span className="font-mono-metric">{rule.find}</span> →{' '}
                    <span className="font-semibold text-dm-accent">{rule.replace || '(empty)'}</span>
                  </span>
                  <button
                    type="button"
                    onClick={() => handleRemoveReplacement(rule.find)}
                    className="text-dm-secondary hover:text-dm-error cursor-pointer shrink-0"
                    title="Remove rule"
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="space-y-2 divide-y divide-dm-border/60">
          <ToggleRow
            label="Preserve Page Background & Watermarks"
            hint="Carry over full-page fills, shaded headers, and background images."
            checked={options.preserve_background}
            onChange={(val) => updateOption('preserve_background', val)}
          />
          <ToggleRow
            label="Embed Fonts in PDF"
            hint="Embed resolved system fonts to lock glyph spacing."
            checked={options.embed_fonts}
            onChange={(val) => updateOption('embed_fonts', val)}
          />
          <ToggleRow
            label="Auto-OCR for Scanned Pages"
            hint="Run vision OCR automatically when no selectable text exists."
            checked={options.auto_ocr}
            onChange={(val) => updateOption('auto_ocr', val)}
          />
        </div>

        {/* OCR Language */}
        <div>
          <label className="block text-xs font-medium text-dm-text mb-1.5">OCR Language</label>
          <div className="grid grid-cols-4 gap-1.5">
            {(['en', 'fr', 'es', 'de'] as OcrLanguage[]).map((lang) => (
              <button
                key={lang}
                type="button"
                onClick={() => updateOption('ocr_lang', lang)}
                className={`py-1.5 rounded-md border text-xs font-mono-metric uppercase transition-colors cursor-pointer ${
                  options.ocr_lang === lang
                    ? 'bg-dm-tint border-dm-accent text-dm-accent font-semibold'
                    : 'bg-dm-canvas border-dm-border text-dm-secondary hover:text-dm-text'
                }`}
              >
                {lang}
              </button>
            ))}
          </div>
        </div>

        {/* Page Range & Quick Page Extractor */}
        <div>
          <div className="flex items-center justify-between mb-1.5">
            <label htmlFor="page-range-input" className="block text-xs font-medium text-dm-text">
              Page Range
            </label>
            {inspect && inspect.page_count > 1 && (
              <button
                type="button"
                disabled={extractingPages}
                onClick={() => void handleExtractPagesPdf()}
                className="inline-flex items-center gap-1 text-[10px] font-medium text-dm-accent hover:underline cursor-pointer disabled:opacity-50"
                title="Extract the specified page range directly as a standalone multi-page PDF"
              >
                <FileDown className="w-3 h-3" />
                <span>{extractingPages ? 'Extracting...' : 'Extract PDF'}</span>
              </button>
            )}
          </div>
          <input
            id="page-range-input"
            type="text"
            value={options.page_range}
            onChange={(e) => updateOption('page_range', e.target.value)}
            placeholder="e.g., 1-3, 5 (blank = all)"
            className="w-full px-2.5 py-1.5 rounded-md border border-dm-border bg-dm-canvas text-xs font-mono-metric text-dm-text placeholder:text-dm-secondary focus:outline-none focus:border-dm-accent"
          />
        </div>

        {/* Image DPI */}
        <div>
          <label className="block text-xs font-medium text-dm-text mb-1.5">Image DPI</label>
          <div className="grid grid-cols-3 gap-1.5">
            {([150, 300, 600] as ImageDpi[]).map((dpiVal) => (
              <button
                key={dpiVal}
                type="button"
                onClick={() => updateOption('dpi', dpiVal)}
                className={`py-1.5 rounded-md border text-xs font-mono-metric transition-colors cursor-pointer ${
                  options.dpi === dpiVal
                    ? 'bg-dm-tint border-dm-accent text-dm-accent font-semibold'
                    : 'bg-dm-canvas border-dm-border text-dm-secondary hover:text-dm-text'
                }`}
              >
                {dpiVal} dpi
              </button>
            ))}
          </div>
        </div>

        {/* Plain Text / Code PDF Theme */}
        <div>
          <label className="block text-xs font-medium text-dm-text mb-1.5">
            Plain Text / Code PDF Theme
          </label>
          <div className="grid grid-cols-3 gap-1.5">
            {(
              [
                { id: 'paper', label: 'Paper', swatch: '#FFFFFF' },
                { id: 'cream', label: 'Cream', swatch: '#FAF5E8' },
                { id: 'midnight', label: 'Midnight', swatch: '#0D1117' },
              ] as Array<{ id: PdfTextTheme; label: string; swatch: string }>
            ).map((item) => (
              <button
                key={item.id}
                type="button"
                onClick={() => updateOption('text_theme', item.id)}
                className={`flex items-center justify-center gap-1.5 py-1.5 px-2 rounded-md border text-xs transition-colors cursor-pointer ${
                  options.text_theme === item.id
                    ? 'bg-dm-tint border-dm-accent text-dm-accent font-semibold'
                    : 'bg-dm-canvas border-dm-border text-dm-secondary hover:text-dm-text'
                }`}
              >
                <span
                  className="w-2.5 h-2.5 rounded-full border border-dm-border shrink-0"
                  style={{ backgroundColor: item.swatch }}
                />
                <span>{item.label}</span>
              </button>
            ))}
          </div>
        </div>
      </div>
    </aside>
  )
}
