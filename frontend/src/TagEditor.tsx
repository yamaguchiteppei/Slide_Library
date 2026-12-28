import { useEffect, useId, useRef, useState, type FormEvent } from 'react'
import { ApiError, getFacets, getPage, updateTags, type Page } from './libraryApi'

const sameTags = (a: string[], b: string[]) => a.length === b.length && a.every((tag) => b.includes(tag))

export function TagEditor({ page, onSaved, onEditingChange }: {
  page: Page
  onSaved: (page: Page) => void
  onEditingChange: (editing: boolean) => void
}) {
  // What the member saw when editing began. Later saves are compared with it.
  const [base, setBase] = useState<Page | null>(null)
  const [draft, setDraft] = useState<string[]>([])
  const [input, setInput] = useState('')
  const [latest, setLatest] = useState<Page | null>(null)
  const [known, setKnown] = useState<string[]>([])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const controllerRef = useRef<AbortController | null>(null)
  const listId = useId()
  useEffect(() => () => controllerRef.current?.abort(), [])

  const begin = () => {
    setBase(page); setDraft(page.tags); setInput(''); setLatest(null); setError('')
    onEditingChange(true)
    const controller = new AbortController()
    controllerRef.current = controller
    getFacets('tags', '', false, controller.signal).then((result) => {
      if (!controller.signal.aborted) setKnown(result.items.map((item) => String(item.value)))
    }).catch(() => { /* Suggestions are optional. */ })
  }
  const end = () => { controllerRef.current?.abort(); setBase(null); setSaving(false); onEditingChange(false) }
  const withInput = () => {
    const tag = input.trim()
    return tag && !draft.includes(tag) ? [...draft, tag] : draft
  }
  const add = (event: FormEvent) => { event.preventDefault(); setDraft(withInput()); setInput('') }

  const save = async () => {
    if (!base) return
    const tags = withInput()
    setDraft(tags); setInput(''); setSaving(true); setError('')
    controllerRef.current?.abort()
    const controller = new AbortController()
    controllerRef.current = controller
    const { signal } = controller
    try {
      let saved: Page
      try {
        saved = await updateTags(page.id, tags, base.revision, signal)
      } catch (cause) {
        if (!(cause instanceof ApiError) || cause.status !== 409) throw cause
        const current = await getPage(page.id, signal)
        // Only something else, such as the role, changed: the tags do not conflict.
        if (!sameTags(current.tags, base.tags)) { setLatest(current); setSaving(false); return }
        saved = await updateTags(page.id, tags, current.revision, signal)
      }
      if (signal.aborted) return
      onSaved(saved)
      end()
    } catch (cause) {
      if (!signal.aborted) setError(cause instanceof ApiError ? cause.message : '保存できませんでした。再試行してください。')
    }
    if (!signal.aborted) setSaving(false)
  }

  const continueWith = (tags: string[]) => {
    if (!latest) return
    onSaved(latest)
    setBase(latest); setDraft(tags); setLatest(null)
  }

  if (!base) return <div className="tag-editor">
    <span className="tag-editor-label">タグ</span>
    {page.tags.length > 0 ? <ul>{page.tags.map((tag) => <li key={tag}>{tag}</li>)}</ul> : <span>なし</span>}
    <button type="button" onClick={begin}>タグを編集</button>
  </div>

  if (latest) {
    const added = draft.filter((tag) => !base.tags.includes(tag))
    const removed = base.tags.filter((tag) => !draft.includes(tag))
    const merged = [...latest.tags.filter((tag) => !removed.includes(tag)), ...added.filter((tag) => !latest.tags.includes(tag))]
    return <div className="tag-conflict" role="alert">
      <strong>編集中に、ほかの人がタグを変更しました</strong>
      <p>まだ保存していません。最新のタグを確認して、もう一度編集してください。</p>
      <dl><dt>最新のタグ</dt><dd>{latest.tags.join('、') || 'なし'}</dd><dt>あなたの編集</dt><dd>{draft.join('、') || 'なし'}</dd></dl>
      <div className="metadata-actions">
        <button type="button" onClick={() => continueWith(latest.tags)}>最新のタグから編集し直す</button>
        <button type="button" className="metadata-save" onClick={() => continueWith(merged)}>自分の変更を最新に加える</button>
      </div>
    </div>
  }

  return <div className="tag-editing">
    <ul aria-label="編集中のタグ">{draft.map((tag) => <li key={tag}>{tag}<button type="button" disabled={saving} aria-label={`${tag}を外す`} onClick={() => setDraft(draft.filter((item) => item !== tag))}>×</button></li>)}</ul>
    <form onSubmit={add}>
      <input value={input} list={listId} maxLength={100} autoFocus disabled={saving} aria-label="追加するタグ" placeholder="例: LLM" onChange={(event) => setInput(event.target.value)} />
      <datalist id={listId}>{known.filter((tag) => !draft.includes(tag)).map((tag) => <option key={tag} value={tag} />)}</datalist>
      <button type="submit" disabled={saving || !input.trim()}>追加</button>
    </form>
    {error && <p className="download-error" role="alert">{error}</p>}
    <div className="metadata-actions"><button type="button" disabled={saving} onClick={end}>キャンセル</button><button type="button" className="metadata-save" disabled={saving} onClick={() => { void save() }}>{saving ? '保存中…' : 'タグを保存'}</button></div>
  </div>
}
