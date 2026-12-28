export type DocumentSummary = {
  id: string
  title: string
  authors: string[]
  folderPath: string[]
  category?: string | null
  presentationYear?: number | null
  /** Guesses, sent only while the confirmed value above is missing. */
  authorCandidates?: string[]
  categoryCandidate?: string | null
  presentationYearCandidate?: number | null
}

export type DocumentDetail = DocumentSummary & {
  fileName: string
  format: 'pdf' | 'pptx'
  coverHeading?: string | null
  creatorCandidate?: string | null
  creatorCandidateSource?: 'cover' | 'filename' | null
  titleConfirmed?: boolean
  origin?: { kind: 'upload' | 'google_drive' }
}

export type DocumentMetadata = {
  title: string
  authors: string[]
  category: string | null
  presentationYear: number | null
}

export type PageSummary = {
  id: string
  documentId: string
  pageNumber: number
  heading: string
  summary: string
  slideRole?: string | null
  slideRoleCandidate?: string | null
  tags: string[]
  revision: number
  previewUrl: string | null
  document: DocumentSummary
}

export type Page = Omit<PageSummary, 'document'> & { document: DocumentDetail }
export type DocumentMatch = { document: DocumentSummary; page: PageSummary; matchedPages: number }
export type ResultList<T> = { items: T[]; total: number }

/** Empty strings mean "no condition"; every value is also a URL parameter. */
export type SearchFilters = {
  tag: string
  folderPath: string
  author: string
  category: string
  presentationYear: string
  slideRole: string
  /** '1' leaves out values that are only inferred. */
  confirmed: string
}
export type FacetField = 'authors' | 'tags' | 'folders' | 'categories' | 'presentationYears' | 'slideRoles'
export type FacetList = { items: { value: string | number; count: number; inferred: number }[]; total: number }

export class ApiError extends Error {
  status: number

  constructor(status: number, detail?: string) {
    super(detail || `API request failed (${status})`)
    this.status = status
  }
}

async function json<T>(path: string, init?: RequestInit, timeoutMs = 15_000): Promise<T> {
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs)
  const onAbort = () => controller.abort()
  init?.signal?.addEventListener('abort', onAbort, { once: true })
  if (init?.signal?.aborted) controller.abort()
  let response: Response
  try {
    response = await fetch(path, { ...init, signal: controller.signal })
  } finally {
    window.clearTimeout(timeout)
    init?.signal?.removeEventListener('abort', onAbort)
  }
  if (!response.ok) {
    const payload: unknown = await response.json().catch(() => null)
    const detail = payload && typeof payload === 'object' && 'detail' in payload &&
      typeof payload.detail === 'string' ? payload.detail : undefined
    throw new ApiError(response.status, detail)
  }
  return response.json() as Promise<T>
}

export type DocumentStatus = {
  id: string
  status: 'pending' | 'ready' | 'failed'
  pageCount: number | null
  error: string | null
}

export function registerDocument(
  details: { file: File; title: string; authors: string[]; folderPath: string[]; category: string; presentationYear: string; requestId: string },
  signal: AbortSignal,
): Promise<{ id: string; status: 'pending' }> {
  const body = new FormData()
  body.append('file', details.file)
  body.append('title', details.title)
  body.append('requestId', details.requestId)
  if (details.category) body.append('category', details.category)
  if (details.presentationYear) body.append('presentationYear', details.presentationYear)
  details.authors.forEach((author) => body.append('authors', author))
  details.folderPath.forEach((folder) => body.append('folderPath', folder))
  return json('/api/documents', { method: 'POST', body, signal }, 60_000)
}

export function getDocumentStatus(id: string, signal: AbortSignal): Promise<DocumentStatus> {
  return json(`/api/documents/${encodeURIComponent(id)}`, { signal })
}

function searchConditions({ confirmed, presentationYear, ...rest }: SearchFilters) {
  return {
    ...Object.fromEntries(Object.entries(rest).filter(([, value]) => value)),
    ...(presentationYear ? { presentationYear: Number(presentationYear) } : {}),
    includeCandidates: !confirmed,
  }
}

export function getFacets(
  field: FacetField, search: string, includeCandidates: boolean, signal: AbortSignal,
): Promise<FacetList> {
  const params = new URLSearchParams({ field, limit: '100' })
  if (search.trim()) params.set('q', search.trim())
  if (includeCandidates) params.set('includeCandidates', 'true')
  return json(`/api/search/facets?${params}`, { signal })
}

function patch<T>(path: string, body: unknown, signal: AbortSignal): Promise<T> {
  return json(path, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal,
  })
}

export function updateDocumentMetadata(
  id: string, changes: Partial<DocumentMetadata>, signal: AbortSignal,
): Promise<DocumentDetail> {
  return patch(`/api/documents/${encodeURIComponent(id)}/metadata`, changes, signal)
}

/** Fails with status 409 if the page changed after the given revision. */
export function updateTags(id: string, tags: string[], revision: number, signal: AbortSignal): Promise<Page> {
  return json(`/api/pages/${encodeURIComponent(id)}/tags`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ tags, revision }), signal,
  })
}

export function updateSlideRole(id: string, slideRole: string | null, signal: AbortSignal): Promise<Page> {
  return patch(`/api/pages/${encodeURIComponent(id)}/metadata`, { slideRole }, signal)
}

function search<T>(
  kind: 'pages' | 'documents', query: string, filters: SearchFilters, offset: number, limit: number, signal: AbortSignal,
): Promise<ResultList<T>> {
  return json(`/api/${kind}/search`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ query: query.trim(), filters: searchConditions(filters), limit, offset }),
    signal,
  })
}

export function searchPages(query: string, filters: SearchFilters, offset: number, limit: number, signal: AbortSignal) {
  return search<PageSummary>('pages', query, filters, offset, limit, signal)
}

export function searchDocuments(query: string, filters: SearchFilters, offset: number, limit: number, signal: AbortSignal) {
  return search<DocumentMatch>('documents', query, filters, offset, limit, signal)
}

export function getPage(id: string, signal: AbortSignal): Promise<Page> {
  return json<Page>(`/api/pages/${encodeURIComponent(id)}`, { signal })
}

export async function getDocumentPages(documentId: string, signal: AbortSignal): Promise<PageSummary[]> {
  const items: PageSummary[] = []
  while (true) {
    const result = await json<ResultList<PageSummary>>(
      `/api/documents/${encodeURIComponent(documentId)}/pages?limit=100&offset=${items.length}`, { signal },
    )
    items.push(...result.items)
    if (result.items.length === 0 || items.length >= result.total) return items
  }
}

function safeDownloadName(name: string) {
  return name.replace(/\\/g, '/').split('/').pop() || 'document'
}

function responseFilename(disposition: string | null, fallback: string) {
  const encoded = disposition?.match(/filename\*\s*=\s*UTF-8''([^;]+)/i)?.[1]
  if (encoded) {
    try { return safeDownloadName(decodeURIComponent(encoded.trim())) } catch { /* use fallback */ }
  }
  const plain = disposition?.match(/filename\s*=\s*"?([^";]+)"?/i)?.[1]
  return safeDownloadName(plain || fallback)
}

export async function getSourceFile(
  documentId: string,
  fallbackName: string,
  signal: AbortSignal,
): Promise<{ blob: Blob; filename: string }> {
  const response = await fetch(`/api/documents/${encodeURIComponent(documentId)}/source`, { signal })
  if (!response.ok) throw new ApiError(response.status)
  return {
    blob: await response.blob(),
    filename: responseFilename(response.headers.get('content-disposition'), fallbackName),
  }
}

export type DriveItem = { id: string; name: string; mimeType: string; size?: string }
export type DriveListing = {
  path: { id: string; name: string }[]
  items: DriveItem[]
  nextPageToken: string | null
}
export function listDriveFiles(folderId: string | undefined, pageToken: string | undefined, signal: AbortSignal): Promise<DriveListing> {
  const params = new URLSearchParams()
  if (folderId) params.set('folderId', folderId)
  if (pageToken) params.set('pageToken', pageToken)
  return json(`/api/drive/files?${params}`, { signal }, 90_000)
}
export function registerDriveDocument(
  details: { fileId: string; title: string; authors: string[]; requestId: string },
  signal: AbortSignal,
): Promise<{ id: string; status: 'pending' }> {
  return json('/api/drive/documents', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(details), signal,
  }, 180_000)
}

export type DriveImportJob = {
  id: string
  folderId: string
  includeSubfolders: boolean
  status: 'pending' | 'running' | 'completed' | 'failed'
  phase: 'scanning' | 'importing' | 'finished'
  total: number
  completed: number
  skipped: number
  failed: number
  error: string | null
  items: { fileId: string; name: string; status: string; documentId: string | null; error: string | null }[]
}
export function startDriveImport(folderId: string, includeSubfolders: boolean, requestId: string, signal: AbortSignal): Promise<DriveImportJob> {
  return json('/api/imports/google-drive', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ folderId, includeSubfolders, requestId }), signal,
  }, 90_000)
}
export function getDriveImport(id: string, signal: AbortSignal): Promise<DriveImportJob> {
  return json(`/api/imports/${encodeURIComponent(id)}`, { signal })
}

export function getLatestDriveImport(signal: AbortSignal): Promise<DriveImportJob | null> {
  return json('/api/imports/google-drive/latest', { signal })
}
