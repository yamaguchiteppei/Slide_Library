import { useEffect, useRef, useState, type FormEvent } from 'react'
import { updateDocumentMetadata, updateSlideRole, type DocumentDetail, type DocumentMetadata, type Page } from './libraryApi'
import { categoryLabels, maxYear, minYear, roleLabels, splitLines } from './metadata'

function useSave() {
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const controllerRef = useRef<AbortController | null>(null)
  useEffect(() => () => controllerRef.current?.abort(), [])
  const save = async (action: (signal: AbortSignal) => Promise<void>) => {
    const controller = new AbortController()
    controllerRef.current = controller
    setSaving(true)
    setError('')
    try {
      await action(controller.signal)
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error && !(cause instanceof DOMException) ? cause.message : '保存できませんでした。再試行してください。')
    } finally {
      if (!controller.signal.aborted) setSaving(false)
    }
  }
  return { saving, error, save }
}

export function DocumentEditor({ documentInfo, onSaved, onCancel }: {
  documentInfo: DocumentDetail
  onSaved: (document: DocumentDetail) => void
  onCancel: () => void
}) {
  const [title, setTitle] = useState(documentInfo.title)
  const [authors, setAuthors] = useState(documentInfo.authors.join('\n'))
  const [category, setCategory] = useState(documentInfo.category ?? '')
  const [year, setYear] = useState(documentInfo.presentationYear?.toString() ?? '')
  const { saving, error, save } = useSave()
  const { authorCandidates = [], categoryCandidate, presentationYearCandidate } = documentInfo
  const cover = documentInfo.coverHeading

  const submit = (event: FormEvent) => {
    event.preventDefault()
    // Send only what changed so that another member's edit is not undone.
    const changes: Partial<DocumentMetadata> = {}
    const nextAuthors = splitLines(authors)
    if (title.trim() !== documentInfo.title) changes.title = title.trim()
    if (nextAuthors.join('\n') !== documentInfo.authors.join('\n')) changes.authors = nextAuthors
    if (category !== (documentInfo.category ?? '')) changes.category = category || null
    if (year !== (documentInfo.presentationYear?.toString() ?? '')) changes.presentationYear = year ? Number(year) : null
    void save(async (signal) => { onSaved(await updateDocumentMetadata(documentInfo.id, changes, signal)) })
  }

  return <form className="metadata-form" onSubmit={submit}>
    <label className="registration-field"><span>資料タイトル <b>必須</b></span><input value={title} required maxLength={500} autoFocus disabled={saving} onChange={(event) => setTitle(event.target.value)} /></label>
    {cover && cover !== title && <button type="button" className="metadata-suggestion" disabled={saving} onClick={() => setTitle(cover)}>表紙の見出し「{cover}」を使う</button>}
    <label className="registration-field"><span>作成者</span><textarea value={authors} rows={2} disabled={saving} placeholder="1行に1人ずつ入力" onChange={(event) => setAuthors(event.target.value)} /></label>
    {authorCandidates.length > 0 && !authors.trim() && <button type="button" className="metadata-suggestion" disabled={saving} onClick={() => setAuthors(authorCandidates.join('\n'))}>推定「{authorCandidates.join('、')}」を使う</button>}
    <div className="metadata-row">
      <label className="registration-field"><span>資料区分</span><select value={category} disabled={saving} onChange={(event) => setCategory(event.target.value)}><option value="">未設定</option>{Object.entries(categoryLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <label className="registration-field"><span>発表年</span><input type="number" min={minYear} max={maxYear} step={1} value={year} disabled={saving} placeholder="未設定" onChange={(event) => setYear(event.target.value)} /></label>
    </div>
    {categoryCandidate && !category && <button type="button" className="metadata-suggestion" disabled={saving} onClick={() => setCategory(categoryCandidate)}>推定「{categoryLabels[categoryCandidate] ?? categoryCandidate}」を使う</button>}
    {presentationYearCandidate && !year && <button type="button" className="metadata-suggestion" disabled={saving} onClick={() => setYear(String(presentationYearCandidate))}>推定「{presentationYearCandidate}年」を使う</button>}
    {error && <p className="download-error" role="alert">{error}</p>}
    <div className="metadata-actions"><button type="button" disabled={saving} onClick={onCancel}>キャンセル</button><button type="submit" className="metadata-save" disabled={saving}>{saving ? '保存中…' : '保存する'}</button></div>
  </form>
}

/** Accepts every guess about the document at once. */
export function CandidateConfirmation({ documentInfo, onSaved }: {
  documentInfo: DocumentDetail
  onSaved: (document: DocumentDetail) => void
}) {
  const { saving, error, save } = useSave()
  const { authorCandidates = [], categoryCandidate, presentationYearCandidate } = documentInfo
  const changes: Partial<DocumentMetadata> = {
    ...(authorCandidates.length > 0 ? { authors: authorCandidates } : {}),
    ...(categoryCandidate ? { category: categoryCandidate } : {}),
    ...(presentationYearCandidate ? { presentationYear: presentationYearCandidate } : {}),
  }
  if (Object.keys(changes).length === 0) return null
  return <div className="candidate-confirmation">
    <button type="button" className="metadata-suggestion" disabled={saving} onClick={() => void save(async (signal) => { onSaved(await updateDocumentMetadata(documentInfo.id, changes, signal)) })}>{saving ? '保存中…' : '推定どおりに確定する'}</button>
    <span>違う場合は「編集」で直せます。</span>
    {error && <p className="download-error" role="alert">{error}</p>}
  </div>
}

export function RoleEditor({ page, onSaved }: { page: Page; onSaved: (page: Page) => void }) {
  const { saving, error, save } = useSave()
  const candidate = page.slideRoleCandidate
  const choose = (role: string) => void save(async (signal) => { onSaved(await updateSlideRole(page.id, role || null, signal)) })
  return <div className="role-editor">
    <label><span>役割</span><select value={page.slideRole ?? ''} disabled={saving} onChange={(event) => choose(event.target.value)}>
      <option value="">未設定</option>{Object.entries(roleLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </select></label>
    {candidate && <button type="button" className="metadata-suggestion" disabled={saving} onClick={() => choose(candidate)}>見出しからの推定「{roleLabels[candidate] ?? candidate}」で確定</button>}
    <span role="status">{saving ? '保存中…' : ''}</span>
    {error && <p className="download-error" role="alert">{error}</p>}
  </div>
}
