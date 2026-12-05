import type { ConversionOptions, FidelityProfile, FormatsResponse } from '../types/api'

export const ACCEPTED_INPUT_EXTENSIONS = [
  '.pdf',
  '.docx',
  '.doc',
  '.odt',
  '.rtf',
  '.html',
  '.htm',
  '.md',
  '.txt',
  '.csv',
  '.json',
  '.xml',
  '.log',
  '.pptx',
  '.xlsx',
  '.epub',
] as const

export const ACCEPT_ATTRIBUTE = ACCEPTED_INPUT_EXTENSIONS.join(',')

export interface FormatMeta {
  ext: string
  label: string
  category: string
  description: string
}

export const FORMAT_META: Record<string, FormatMeta> = {
  pdf: { ext: 'pdf', label: 'PDF', category: 'Fixed Layout', description: 'Portable Document Format' },
  docx: { ext: 'docx', label: 'DOCX', category: 'Word Processor', description: 'Microsoft Word OpenXML' },
  doc: { ext: 'doc', label: 'DOC', category: 'Word Processor', description: 'Legacy Word Document' },
  odt: { ext: 'odt', label: 'ODT', category: 'OpenDocument', description: 'OpenDocument Text' },
  rtf: { ext: 'rtf', label: 'RTF', category: 'Rich Text', description: 'Rich Text Format' },
  html: { ext: 'html', label: 'HTML', category: 'Web Styled', description: 'Styled CSS Web Page' },
  htm: { ext: 'htm', label: 'HTM', category: 'Web Styled', description: 'HTML Document' },
  md: { ext: 'md', label: 'Markdown', category: 'Plain Structured', description: 'Structured Markdown' },
  txt: { ext: 'txt', label: 'TXT', category: 'Plain Text', description: 'Clean UTF-8 Text' },
  pptx: { ext: 'pptx', label: 'PPTX', category: 'Presentation', description: 'PowerPoint Slides' },
  xlsx: { ext: 'xlsx', label: 'XLSX', category: 'Spreadsheet', description: 'Excel Workbook' },
  csv: { ext: 'csv', label: 'CSV', category: 'Tabular', description: 'Comma-Separated Values' },
  json: { ext: 'json', label: 'JSON', category: 'Data', description: 'Formatted JSON' },
  xml: { ext: 'xml', label: 'XML', category: 'Data', description: 'Structured XML' },
  epub: { ext: 'epub', label: 'EPUB', category: 'E-Book', description: 'Reflowable E-Book' },
}

export const DEFAULT_OUTPUT_FORMATS = ['pdf', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx']

export const DEFAULT_FORMATS_RESPONSE: FormatsResponse = {
  inputs: ACCEPTED_INPUT_EXTENSIONS.map((e) => e.replace(/^\./, '')),
  outputs: DEFAULT_OUTPUT_FORMATS,
  matrix: {
    pdf: ['docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx'],
    docx: ['pdf', 'html', 'odt', 'rtf', 'md', 'txt'],
    doc: ['pdf', 'docx', 'html', 'odt', 'rtf', 'md', 'txt'],
    odt: ['pdf', 'docx', 'html', 'rtf', 'md', 'txt'],
    rtf: ['pdf', 'docx', 'html', 'odt', 'md', 'txt'],
    html: ['pdf', 'docx', 'odt', 'rtf', 'md', 'txt'],
    htm: ['pdf', 'docx', 'odt', 'rtf', 'md', 'txt'],
    md: ['pdf', 'docx', 'html', 'odt', 'rtf', 'txt'],
    txt: ['pdf', 'docx', 'html', 'odt', 'rtf', 'md'],
    csv: ['pdf', 'html', 'md', 'txt'],
    json: ['pdf', 'html', 'md', 'txt'],
    xml: ['pdf', 'html', 'md', 'txt'],
    log: ['pdf', 'html', 'txt'],
    pptx: ['pdf', 'html'],
    xlsx: ['pdf', 'html', 'csv'],
    epub: ['pdf', 'html', 'docx', 'txt'],
  },
}

export const FIDELITY_PROFILES: Array<{
  id: FidelityProfile
  title: string
  badge: string
  description: string
}> = [
  {
    id: 'exact',
    title: 'Exact Replica',
    badge: 'Layout Lock',
    description: 'Preserves exact coordinates, backgrounds, colors, and typography.',
  },
  {
    id: 'flow',
    title: 'Editable Flow',
    badge: 'Semantic',
    description: 'Reconstructs clean editable paragraphs, tables, and styled runs.',
  },
  {
    id: 'ocr',
    title: 'OCR Scan',
    badge: 'Vision',
    description: 'Extracts text, estimated font sizes, and color fills from page images.',
  },
]

export const DEFAULT_CONVERSION_OPTIONS: ConversionOptions = {
  preserve_background: true,
  embed_fonts: true,
  auto_ocr: true,
  ocr_lang: 'en',
  page_range: '',
  dpi: 300,
  text_theme: 'paper',
  font_overrides: {},
}

export function normalizeExt(extOrFilename: string): string {
  const cleaned = extOrFilename.trim().toLowerCase()
  const dotIdx = cleaned.lastIndexOf('.')
  if (dotIdx !== -1) {
    return cleaned.slice(dotIdx + 1)
  }
  return cleaned.replace(/^\./, '')
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 B'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

export function formatDurationMs(ms?: number | null): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return '—'
  if (ms < 1000) return `${Math.round(ms)} ms`
  return `${(ms / 1000).toFixed(2)} s`
}

export function getAllowedTargets(
  sourceExt: string,
  formats: FormatsResponse,
  recommendedTargets?: string[],
): string[] {
  const ext = normalizeExt(sourceExt)
  const fromMatrix = formats.matrix[ext]
  if (fromMatrix && fromMatrix.length > 0) {
    return fromMatrix.map(normalizeExt)
  }
  if (recommendedTargets && recommendedTargets.length > 0) {
    return recommendedTargets.map(normalizeExt)
  }
  if (ext === 'pdf') {
    return ['docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx']
  }
  return ['pdf', 'docx', 'html', 'odt', 'rtf', 'md', 'txt'].filter((t) => t !== ext)
}

export function getDefaultTarget(
  sourceExt: string,
  formats: FormatsResponse,
  recommendedTargets?: string[],
): string {
  const ext = normalizeExt(sourceExt)
  if (recommendedTargets && recommendedTargets.length > 0) {
    return normalizeExt(recommendedTargets[0])
  }
  const allowed = getAllowedTargets(ext, formats, recommendedTargets)
  if (ext === 'pdf') {
    return allowed.includes('docx') ? 'docx' : allowed[0] || 'html'
  }
  return allowed.includes('pdf') ? 'pdf' : allowed[0] || 'pdf'
}

export function detectDirectionLabel(sourceExt?: string | null, targetExt?: string | null): string {
  const src = sourceExt ? normalizeExt(sourceExt) : ''
  const dst = targetExt ? normalizeExt(targetExt) : ''
  if (!src && !dst) return 'Doc ↔ PDF'
  if (src === 'pdf' && dst && dst !== 'pdf') return 'PDF -> Doc'
  if (src && src !== 'pdf' && dst === 'pdf') return 'Doc -> PDF'
  if (src && dst) return `${src.toUpperCase()} -> ${dst.toUpperCase()}`
  if (src === 'pdf') return 'PDF -> Doc'
  return 'Doc -> PDF'
}
