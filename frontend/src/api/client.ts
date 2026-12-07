import type {
  BatchConvertItem,
  BatchConvertResponse,
  BatchStatusResponse,
  ConvertRequest,
  ConvertStartResponse,
  FormatsResponse,
  HealthResponse,
  HistoryResponse,
  InspectResponse,
  JobStatusResponse,
  OpenInAppResponse,
  OpenTargetsResponse,
  SystemFontsResponse,
} from '../types/api'

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

async function requestJson<T>(input: RequestInfo | URL, init?: RequestInit): Promise<T> {
  const response = await fetch(input, init)
  if (!response.ok) {
    let message = `Request failed (${response.status})`
    try {
      const data = (await response.json()) as { detail?: string; message?: string; error?: string }
      message = data.detail || data.message || data.error || message
    } catch {
      const text = await response.text().catch(() => '')
      if (text) message = text
    }
    throw new ApiError(message, response.status)
  }
  return (await response.json()) as T
}

export function resolveApiUrl(pathOrUrl?: string | null): string {
  if (!pathOrUrl) return ''
  if (pathOrUrl.startsWith('http://') || pathOrUrl.startsWith('https://') || pathOrUrl.startsWith('data:')) {
    return pathOrUrl
  }
  return pathOrUrl.startsWith('/') ? pathOrUrl : `/${pathOrUrl}`
}

export function fetchHealth(): Promise<HealthResponse> {
  return requestJson<HealthResponse>('/api/health')
}

export function fetchFormats(): Promise<FormatsResponse> {
  return requestJson<FormatsResponse>('/api/formats')
}

export function fetchSystemFonts(): Promise<SystemFontsResponse> {
  return requestJson<SystemFontsResponse>('/api/system-fonts')
}

export function inspectDocument(file: File): Promise<InspectResponse> {
  const formData = new FormData()
  formData.append('file', file)
  return requestJson<InspectResponse>('/api/inspect', {
    method: 'POST',
    body: formData,
  })
}

export function startConversion(payload: ConvertRequest): Promise<ConvertStartResponse> {
  return requestJson<ConvertStartResponse>('/api/convert', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
}

export function fetchJobStatus(jobId: string): Promise<JobStatusResponse> {
  return requestJson<JobStatusResponse>(`/api/jobs/${encodeURIComponent(jobId)}`)
}

export function getJobDownloadUrl(jobId: string, downloadUrl?: string | null): string {
  if (downloadUrl) return resolveApiUrl(downloadUrl)
  return `/api/jobs/${encodeURIComponent(jobId)}/download`
}

export function startBatchConversion(items: BatchConvertItem[]): Promise<BatchConvertResponse> {
  return requestJson<BatchConvertResponse>('/api/batch/convert', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ items }),
  })
}

export function fetchBatchStatus(batchId: string): Promise<BatchStatusResponse> {
  return requestJson<BatchStatusResponse>(`/api/batch/${encodeURIComponent(batchId)}`)
}

export function getBatchDownloadUrl(batchId: string): string {
  return `/api/batch/${encodeURIComponent(batchId)}/download`
}

export function fetchHistory(): Promise<HistoryResponse> {
  return requestJson<HistoryResponse>('/api/history')
}

export function deleteHistoryItem(jobId: string): Promise<{ deleted?: boolean; status?: string }> {
  return requestJson<{ deleted?: boolean; status?: string }>(`/api/history/${encodeURIComponent(jobId)}`, {
    method: 'DELETE',
  })
}

export function fetchOpenTargets(jobId: string): Promise<OpenTargetsResponse> {
  return requestJson<OpenTargetsResponse>(
    `/api/jobs/${encodeURIComponent(jobId)}/open-targets`,
  )
}

export function openJobInApp(
  jobId: string,
  appId: string,
  forceSystemDefault = false,
  pageRange?: string,
): Promise<OpenInAppResponse> {
  const payload: { app_id: string; force_system_default: boolean; page_range?: string } = {
    app_id: appId,
    force_system_default: forceSystemDefault,
  }
  if (pageRange && pageRange.trim()) {
    payload.page_range = pageRange.trim()
  }
  return requestJson<OpenInAppResponse>(
    `/api/jobs/${encodeURIComponent(jobId)}/open-in`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
  )
}

export async function downloadExtractedPagesPdf(
  fileId: string,
  pageRange: string,
  filenameHint = 'extracted_pages.pdf',
): Promise<void> {
  const response = await fetch(`/api/files/${encodeURIComponent(fileId)}/extract-pages`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ page_range: pageRange }),
  })
  if (!response.ok) {
    throw new ApiError(`Failed to extract pages (${response.status})`, response.status)
  }
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filenameHint
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}
