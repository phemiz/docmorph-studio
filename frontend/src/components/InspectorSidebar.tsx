import { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  ChevronDown,
  Palette,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Sparkles,
  Type,
} from 'lucide-react'
import type {
  ConversionOptions,
  DetectedFont,
  ImageDpi,
  InspectResponse,
  OcrLanguage,
  PdfTextTheme,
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

function ColorSwatchList({ title, colors }: { title: string; colors: string[] }) {
  if (!colors || colors.length === 0) return null
  return (
    <div>
      <div className="text-[11px] font-medium text-dm-secondary mb-1.5">{title}</div>
      <div className="flex flex-wrap gap-1.5">
        {colors.slice(0, 12).map((hex) => (
          <div
            key={`${title}-${hex}`}
            className="flex items-center gap-1.5 px-2 py-1 rounded-md border border-dm-border bg-dm-canvas"
          >
            <span
              className="w-3 h-3 rounded-xs border border-dm-border shrink-0"
              style={{ backgroundColor: hex }}
            />
            <span className="font-mono-metric text-[11px] text-dm-text">{hex.toUpperCase()}</span>
          </div>
        ))}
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
  if (!open) return null

  const fingerprint = inspect?.fingerprint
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
                  <div className="inline-flex items-center gap-2 px-2.5 py-1 rounded-md border border-dm-border bg-dm-canvas">
                    <span
                      className="w-3.5 h-3.5 rounded-xs border border-dm-border"
                      style={{ backgroundColor: fingerprint.page_background_color }}
                    />
                    <span className="font-mono-metric text-xs text-dm-text">
                      {fingerprint.page_background_color.toUpperCase()}
                    </span>
                  </div>
                </div>
              )}

              <ColorSwatchList title="Text Colors" colors={fingerprint.text_colors} />
              <ColorSwatchList title="Fill & Highlight Colors" colors={fingerprint.background_colors} />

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
        <h3 className="text-xs font-semibold text-dm-text">Precision Controls</h3>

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

        {/* Page Range */}
        <div>
          <label htmlFor="page-range-input" className="block text-xs font-medium text-dm-text mb-1.5">
            Page Range
          </label>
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
