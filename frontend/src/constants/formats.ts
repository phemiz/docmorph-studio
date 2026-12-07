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
  '.ppt',
  '.ppsx',
  '.pps',
  '.potx',
  '.pptm',
  '.odp',
  '.xlsx',
  '.epub',
  '.cdr',
  '.cdt',
  '.cmx',
  '.svg',
  '.psd',
  '.psb',
  '.jpg',
  '.jpeg',
  '.png',
  '.webp',
  '.bmp',
  '.tif',
  '.tiff',
  '.gif',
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
  pptx: { ext: 'pptx', label: 'PPTX', category: 'PowerPoint', description: 'PowerPoint Presentation' },
  ppt: { ext: 'ppt', label: 'PPT', category: 'PowerPoint', description: 'Legacy PowerPoint Deck' },
  ppsx: { ext: 'ppsx', label: 'PPSX', category: 'PowerPoint', description: 'PowerPoint Slide Show' },
  pps: { ext: 'pps', label: 'PPS', category: 'PowerPoint', description: 'Legacy PowerPoint Show' },
  potx: { ext: 'potx', label: 'POTX', category: 'PowerPoint', description: 'PowerPoint Template' },
  pptm: { ext: 'pptm', label: 'PPTM', category: 'PowerPoint', description: 'Macro-Enabled Deck' },
  odp: { ext: 'odp', label: 'ODP', category: 'OpenDocument', description: 'OpenDocument Presentation' },
  cdr: { ext: 'cdr', label: 'CDR', category: 'CorelDRAW', description: 'CorelDRAW (Requires CorelDRAW)' },
  cdt: { ext: 'cdt', label: 'CDT', category: 'CorelDRAW', description: 'CorelDRAW Template' },
  cmx: { ext: 'cmx', label: 'CMX', category: 'CorelDRAW', description: 'Corel Presentation Exchange' },
  svg: { ext: 'svg', label: 'SVG', category: 'CorelDRAW Vector', description: 'CorelDRAW Editable Vector' },
  psd: { ext: 'psd', label: 'PSD', category: 'Photoshop', description: 'Adobe Photoshop Document' },
  psb: { ext: 'psb', label: 'PSB', category: 'Photoshop', description: 'Photoshop Large Document' },
  jpg: { ext: 'jpg', label: 'JPG', category: 'Image', description: 'JPEG Raster Image' },
  jpeg: { ext: 'jpeg', label: 'JPEG', category: 'Image', description: 'JPEG Raster Image' },
  png: { ext: 'png', label: 'PNG', category: 'Image', description: 'Portable Network Graphics' },
  webp: { ext: 'webp', label: 'WEBP', category: 'Image', description: 'WebP Image' },
  bmp: { ext: 'bmp', label: 'BMP', category: 'Image', description: 'Bitmap Image' },
  tif: { ext: 'tif', label: 'TIF', category: 'Image', description: 'TIFF Image' },
  tiff: { ext: 'tiff', label: 'TIFF', category: 'Image', description: 'Multi-page TIFF Image' },
  gif: { ext: 'gif', label: 'GIF', category: 'Image', description: 'GIF Image' },
  xlsx: { ext: 'xlsx', label: 'XLSX', category: 'Spreadsheet', description: 'Excel Workbook' },
  csv: { ext: 'csv', label: 'CSV', category: 'Tabular', description: 'Comma-Separated Values' },
  json: { ext: 'json', label: 'JSON', category: 'Data', description: 'Formatted JSON' },
  xml: { ext: 'xml', label: 'XML', category: 'Data', description: 'Structured XML' },
  epub: { ext: 'epub', label: 'EPUB', category: 'E-Book', description: 'Reflowable E-Book' },
}

export const DEFAULT_OUTPUT_FORMATS = ['pdf', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'ppt', 'psd', 'svg', 'cdr']

export const DEFAULT_FORMATS_RESPONSE: FormatsResponse = {
  inputs: ACCEPTED_INPUT_EXTENSIONS.map((e) => e.replace(/^\./, '')),
  outputs: DEFAULT_OUTPUT_FORMATS,
  matrix: {
    pdf: ['docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'ppt', 'psd', 'svg', 'cdr'],
    docx: ['pdf', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'psd', 'svg', 'cdr'],
    doc: ['pdf', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'psd', 'svg', 'cdr'],
    odt: ['pdf', 'docx', 'html', 'rtf', 'md', 'txt', 'pptx', 'psd', 'svg', 'cdr'],
    rtf: ['pdf', 'docx', 'html', 'odt', 'md', 'txt', 'pptx', 'psd', 'svg', 'cdr'],
    html: ['pdf', 'docx', 'odt', 'rtf', 'md', 'txt', 'pptx', 'psd', 'svg', 'cdr'],
    htm: ['pdf', 'docx', 'odt', 'rtf', 'md', 'txt', 'pptx', 'psd', 'svg', 'cdr'],
    md: ['pdf', 'docx', 'html', 'odt', 'rtf', 'txt', 'pptx', 'psd', 'svg'],
    txt: ['pdf', 'docx', 'html', 'odt', 'rtf', 'md', 'pptx', 'psd', 'svg'],
    csv: ['pdf', 'docx', 'html', 'md', 'txt', 'pptx'],
    json: ['pdf', 'html', 'md', 'txt', 'docx'],
    xml: ['pdf', 'html', 'md', 'txt', 'docx'],
    log: ['pdf', 'html', 'md', 'txt', 'docx'],
    pptx: ['pdf', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'ppt', 'psd', 'svg', 'cdr'],
    ppt: ['pdf', 'pptx', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'psd', 'svg', 'cdr'],
    ppsx: ['pdf', 'pptx', 'ppt', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'psd', 'svg'],
    pps: ['pdf', 'pptx', 'ppt', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'psd', 'svg'],
    potx: ['pdf', 'pptx', 'ppt', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'psd', 'svg'],
    pptm: ['pdf', 'pptx', 'ppt', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'psd', 'svg'],
    odp: ['pdf', 'pptx', 'ppt', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'psd', 'svg'],
    cdr: ['pdf', 'svg', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'ppt', 'psd'],
    cdt: ['pdf', 'svg', 'cdr', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'psd'],
    cmx: ['pdf', 'svg', 'cdr', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'psd'],
    svg: ['pdf', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'psd', 'cdr'],
    psd: ['pdf', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'svg', 'cdr'],
    psb: ['pdf', 'psd', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'svg', 'cdr'],
    jpg: ['pdf', 'svg', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'ppt', 'psd', 'cdr'],
    jpeg: ['pdf', 'svg', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'ppt', 'psd', 'cdr'],
    png: ['pdf', 'svg', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'ppt', 'psd', 'cdr'],
    webp: ['pdf', 'svg', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'ppt', 'psd', 'cdr'],
    bmp: ['pdf', 'svg', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'ppt', 'psd', 'cdr'],
    tif: ['pdf', 'svg', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'ppt', 'psd', 'cdr'],
    tiff: ['pdf', 'svg', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'ppt', 'psd', 'cdr'],
    gif: ['pdf', 'svg', 'docx', 'html', 'odt', 'rtf', 'md', 'txt', 'pptx', 'ppt', 'psd', 'cdr'],
    xlsx: ['pdf', 'html', 'txt', 'md', 'docx', 'pptx'],
    epub: ['pdf', 'docx', 'html', 'md', 'txt'],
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
  color_overrides: {},
  text_replacements: [],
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
