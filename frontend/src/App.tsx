import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { flushSync } from 'react-dom'
import { Brand } from './Brand'
import { FilterPanel } from './FilterPanel'
import { CandidateConfirmation, DocumentEditor, RoleEditor } from './MetadataEditor'
import { NotFoundPage } from './NotFoundPage'
import { RegistrationPage } from './RegistrationPage'
import { SlidePreview } from './SlidePreview'
import { TagEditor } from './TagEditor'
import { categoryLabels, roleLabels } from './metadata'
import {
  ApiError,
  getDocumentPages,
  getPage,
  getSourceFile,
  searchDocuments,
  searchPages,
  type DocumentDetail,
  type DocumentMatch,
  type DocumentSummary,
  type Page,
  type PageSummary,
  type ResultList,
  type SearchFilters,
} from './libraryApi'

type ResultType = 'slides' | 'decks'
type SearchStatus = 'ready' | 'loading' | 'error'
const pageSize = 12

/** `offset` counts fetched results, including the duplicates that were skipped. */
type Results<T> = ResultList<T> & { offset: number }
const noResults = { items: [], total: 0, offset: 0 }

function firstResults<T>(list: ResultList<T>): Results<T> {
  return { items: list.items, total: list.total, offset: list.items.length }
}

/** Appends the next results, skipping any that moved because of new documents. */
function append<T>(current: Results<T>, next: ResultList<T>, id: (item: T) => string): Results<T> {
  const known = new Set(current.items.map(id))
  return { items: [...current.items, ...next.items.filter((item) => !known.has(id(item)))], total: next.total, offset: current.offset + next.items.length }
}
const emptyFilters: SearchFilters = {
  tag: '', folderPath: '', author: '', category: '', presentationYear: '', slideRole: '', confirmed: '',
}
const filterKeys = Object.keys(emptyFilters) as (keyof SearchFilters)[]
const filterLabels: Record<keyof SearchFilters, string> = {
  tag: 'タグ', folderPath: 'ディレクトリ', author: '作成者', category: '資料区分', presentationYear: '発表年', slideRole: '役割', confirmed: '推定値',
}

function sameFilters(a: SearchFilters, b: SearchFilters) {
  return filterKeys.every((key) => a[key] === b[key])
}

function filterText(key: keyof SearchFilters, value: string) {
  if (key === 'category') return categoryLabels[value] ?? value
  if (key === 'slideRole') return roleLabels[value] ?? value
  if (key === 'presentationYear') return `${value}年`
  if (key === 'confirmed') return '含めない'
  return key === 'folderPath' ? value.split('/').join(' / ') : value
}

function runViewTransition(change: () => void): Promise<void> {
  if (!document.startViewTransition || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    flushSync(change)
    return Promise.resolve()
  }
  return document.startViewTransition(() => flushSync(change)).updateCallbackDone
}

/** Ignores filter values that the API would refuse, such as those of an old link. */
function readFilters(params: URLSearchParams): SearchFilters {
  const filters = Object.fromEntries(filterKeys.map((key) => [key, params.get(key) ?? ''])) as SearchFilters
  if (!Object.hasOwn(categoryLabels, filters.category)) filters.category = ''
  if (!Object.hasOwn(roleLabels, filters.slideRole)) filters.slideRole = ''
  if (!/^\d{4}$/.test(filters.presentationYear)) filters.presentationYear = ''
  return filters
}

function readUrl() {
  const params = new URLSearchParams(location.search)
  const slide = params.get('slide')
  const deck = params.get('deck')
  return {
    query: params.get('q') ?? '',
    resultType: params.get('view') === 'decks' ? 'decks' as ResultType : 'slides' as ResultType,
    filters: readFilters(params),
    selected: slide || deck || '',
    selectedType: slide ? 'slide' as const : 'deck' as const,
  }
}

function isNotFoundRoute() {
  return location.pathname !== '/' && location.pathname !== '/register'
}

function displayHeading(page: PageSummary) {
  return page.heading || `p.${page.pageNumber} · 見出しなし`
}

function pageBadges(page: PageSummary) {
  const roleCode = page.slideRole ?? page.slideRoleCandidate
  const role = roleCode && roleCode !== 'other'
    ? roleLabels[roleCode] ?? roleCode
    : null
  const inferred = !page.slideRole && !!page.slideRoleCandidate
  return [
    ...(role ? [{
      key: `role-${roleCode}`, label: role,
      kind: inferred ? 'role-candidate' : 'role',
      title: inferred ? '見出しから推定した役割' : undefined,
    }] : []),
    ...page.tags.filter((tag) => tag !== role).map((tag) => ({
      key: `tag-${tag}`, label: tag, kind: 'tag', title: undefined,
    })),
  ]
}

function SearchSkeleton({ gridStyle }: { gridStyle: CSSProperties }) {
  return <div className="search-loading" role="status" aria-live="polite">
    <span className="search-loading-label">読み込み中…</span>
    <div className="result-grid" style={gridStyle} aria-hidden="true">
      {Array.from({ length: 6 }, (_, index) => <div className="result-skeleton" key={index}>
        <div className="result-skeleton-image" /><div className="result-skeleton-title" /><div className="result-skeleton-meta" />
      </div>)}
    </div>
  </div>
}

type SearchMessageProps = { kind: 'empty' } | { kind: 'error'; onRetry: () => void }

function SearchMessage(props: SearchMessageProps) {
  const failed = props.kind === 'error'
  return <div className="search-message" role={failed ? 'alert' : 'status'}>
    <img className="mascot mascot--message" src={failed ? '/slide-mascot-error.png' : '/slide-mascot-empty.png'} alt="" />
    <h2>{failed ? 'スライドを読み込めませんでした' : '資料がありません'}</h2>
    {props.kind === 'error' && <><p>検索条件は保持されています。接続を確認して再試行してください。</p><button type="button" onClick={props.onRetry}>再試行</button></>}
  </div>
}

/** The creator and the year; a guess is always marked as one. */
function documentFacts(document: DocumentSummary) {
  const { authors, authorCandidates = [], presentationYear, presentationYearCandidate } = document
  return [
    authors.length > 0 ? authors.join('・') : authorCandidates.length > 0 ? `${authorCandidates.join('・')}（推定）` : '',
    presentationYear ? `${presentationYear}年` : presentationYearCandidate ? `${presentationYearCandidate}年（推定）` : '',
  ]
}

function ResultCard({
  page, deck, onClick, activeTransitionName,
}: { page?: PageSummary; deck?: DocumentMatch; onClick: () => void; activeTransitionName: string }) {
  const preview = page ?? deck?.page
  if (!preview) return null
  const transitionName = page ? `slide-${page.id}` : `deck-${deck!.document.id}`
  const title = page ? displayHeading(page) : deck!.document.title
  const facts = [
    ...documentFacts(preview.document),
    page ? `p.${page.pageNumber}` : `一致 ${deck!.matchedPages}ページ`,
  ].filter(Boolean)
  const badges = page ? pageBadges(page) : []
  return <button type="button" className="result-card" onClick={onClick} aria-label={`${title}の詳細を開く`}>
    <div className="thumbnail" style={{ viewTransitionName: activeTransitionName === transitionName ? transitionName : 'none' }}><SlidePreview page={preview} /></div>
    <div className="card-copy">
      <div className="card-heading">{title}</div>
      {page && <div className="card-deck" title={preview.document.title}>{preview.document.title}</div>}
      <div className="card-meta">{facts.join(' · ')}</div>
      {badges.length > 0 && <div className="card-tags">{badges.map((badge) => <span className={`card-tag card-tag--${badge.kind}`} key={badge.key} title={badge.title}>{badge.label}</span>)}</div>}
    </div>
  </button>
}

const categoryText = (value?: string | null) => value ? categoryLabels[value] ?? value : ''
const yearText = (value?: number | null) => value ? `${value}年` : ''

function Fact({ value, candidate, empty }: { value: string; candidate?: string; empty: string }) {
  if (value || !candidate) return value || empty
  return <>{candidate} <span className="detail-tag detail-tag--role-candidate" title="ファイル名・フォルダ名・表紙から推定した値">推定</span></>
}

function Detail({
  id, kind, overlay, onClose, onSelectSlide, onMissing, onFallbackDeck, onPageSaved, onDocumentSaved,
}: {
  id: string
  kind: 'slide' | 'deck'
  overlay: boolean
  onClose: () => void
  onSelectSlide: (id: string) => void
  onMissing: () => void
  onFallbackDeck: (id: string) => void
  onPageSaved: (page: Page) => void
  onDocumentSaved: (document: DocumentDetail) => void
}) {
  const closeRef = useRef<HTMLButtonElement>(null)
  const shellRef = useRef<HTMLElement>(null)
  const onMissingRef = useRef(onMissing)
  const onFallbackDeckRef = useRef(onFallbackDeck)
  const downloadControllerRef = useRef<AbortController | null>(null)
  useEffect(() => {
    onMissingRef.current = onMissing
    onFallbackDeckRef.current = onFallbackDeck
  }, [onMissing, onFallbackDeck])
  const [page, setPage] = useState<Page | null>(null)
  const [related, setRelated] = useState<PageSummary[]>([])
  const [status, setStatus] = useState<SearchStatus>('loading')
  const [retry, setRetry] = useState(0)
  const [editing, setEditing] = useState(false)
  const [editingTags, setEditingTags] = useState(false)
  const locked = editing || editingTags
  const [downloadStatus, setDownloadStatus] = useState<'idle' | 'loading' | 'error'>('idle')

  useEffect(() => () => downloadControllerRef.current?.abort(), [])

  useEffect(() => {
    const controller = new AbortController()
    const load = async () => {
      try {
        if (kind === 'slide') {
          const selectedPage = await getPage(id, controller.signal)
          const pages = await getDocumentPages(selectedPage.documentId, controller.signal)
          if (controller.signal.aborted) return
          setPage(selectedPage)
          setRelated(pages.sort((a, b) => a.pageNumber - b.pageNumber))
        } else {
          const pages = await getDocumentPages(id, controller.signal)
          if (pages.length === 0) { setStatus('ready'); return }
          const firstPage = await getPage(pages[0].id, controller.signal)
          if (controller.signal.aborted) return
          setPage(firstPage)
          setRelated(pages.sort((a, b) => a.pageNumber - b.pageNumber))
        }
        setStatus('ready')
      } catch (error) {
        if (controller.signal.aborted) return
        if (error instanceof ApiError && error.status === 404 && kind === 'slide') {
          const fallback = new URLSearchParams(location.search).get('deck')
          if (fallback) { onFallbackDeckRef.current(fallback); return }
        }
        if (error instanceof ApiError && error.status === 404 && !overlay) onMissingRef.current()
        else setStatus('error')
      }
    }
    void load()
    return () => controller.abort()
  }, [id, kind, overlay, retry])

  useEffect(() => {
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !locked) onClose()
      if (event.key !== 'Tab' || !overlay || !shellRef.current) return
      const focusable = [...shellRef.current.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled)')]
      const first = focusable[0]
      const last = focusable[focusable.length - 1]
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus() }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
    }
    document.addEventListener('keydown', handleKey)
    return () => document.removeEventListener('keydown', handleKey)
  }, [onClose, overlay, locked])

  useEffect(() => { closeRef.current?.focus() }, [])

  const documentInfo = page?.document
  // The cover heading is only an extracted candidate; a confirmed title replaces it.
  const heading = documentInfo && (documentInfo.titleConfirmed ? documentInfo.title : documentInfo.coverHeading || documentInfo.title)
  const selectedIndex = kind === 'slide' ? related.findIndex((item) => item.id === id) : -1
  const savePage = (saved: Page) => { setPage(saved); onPageSaved(saved) }
  const saveDocument = (saved: DocumentDetail) => {
    // Candidates of old documents are extracted only when a page is opened.
    if (page) setPage({ ...page, document: { ...saved, coverHeading: saved.coverHeading ?? page.document.coverHeading, creatorCandidate: saved.creatorCandidate ?? page.document.creatorCandidate, authorCandidates: saved.authors.length > 0 || saved.authorCandidates?.length ? saved.authorCandidates : page.document.authorCandidates } })
    setEditing(false)
    onDocumentSaved(saved)
  }
  const downloadSource = async () => {
    if (!documentInfo) return
    downloadControllerRef.current?.abort()
    const controller = new AbortController()
    downloadControllerRef.current = controller
    setDownloadStatus('loading')
    try {
      const { blob, filename } = await getSourceFile(documentInfo.id, documentInfo.fileName, controller.signal)
      if (controller.signal.aborted) return
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = filename
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
      setDownloadStatus('idle')
    } catch {
      if (!controller.signal.aborted) setDownloadStatus('error')
    }
  }
  return <div className={overlay ? 'detail-backdrop' : 'detail-page'} onMouseDown={(event) => { if (overlay && !locked && event.target === event.currentTarget) onClose() }}>
    <section ref={shellRef} className="detail-shell" role={overlay ? 'dialog' : undefined} aria-modal={overlay ? true : undefined} aria-label="資料の詳細">
      <div className="detail-header"><span>Slide Library</span><button ref={closeRef} type="button" onClick={onClose}>{overlay ? '閉じる' : '一覧に戻る'} <span aria-hidden="true">×</span></button></div>
      {status === 'loading' && <div className="detail-message" role="status">読み込み中…</div>}
      {status === 'error' && <div className="detail-message" role="alert"><p>スライドを読み込めませんでした</p><button type="button" onClick={() => { setStatus('loading'); setRetry((value) => value + 1) }}>再試行</button></div>}
      {status === 'ready' && !page && <div className="detail-message" role="status"><p>ページを準備中です。</p><button type="button" onClick={() => { setStatus('loading'); setRetry((value) => value + 1) }}>再読み込み</button></div>}
      {status === 'ready' && page && documentInfo && <div className="detail-main">
        <div className="detail-title">
          {heading !== documentInfo.title && <p className="detail-document-title">{documentInfo.title}</p>}
          <h2>{heading}</h2>
          <div className="detail-labels">
            {kind === 'slide' && <span className="detail-page-number">p.{page.pageNumber} / {related.length}</span>}
            {kind === 'slide' && pageBadges(page).map((badge) => <span className={`detail-tag detail-tag--${badge.kind}`} key={badge.key} title={badge.title}>{badge.label}</span>)}
          </div>
        </div>
        <div className="detail-visual">
          <div className="detail-artwork" style={{ viewTransitionName: kind === 'slide' ? `slide-${id}` : `deck-${id}` }}><SlidePreview page={page} /></div>
          {kind === 'slide' && <div className="slide-navigation"><span>同じ資料の前後のページ</span><div>
            <button type="button" disabled={selectedIndex <= 0} onClick={() => onSelectSlide(related[selectedIndex - 1].id)}>前へ</button>
            <button type="button" disabled={selectedIndex < 0 || selectedIndex >= related.length - 1} onClick={() => onSelectSlide(related[selectedIndex + 1].id)}>次へ</button>
          </div></div>}
          <div className="same-deck"><div className="section-title"><h3>同じ資料の他のページ</h3><span>{related.length}ページ</span></div><div className="same-deck-row">
            {related.map((item) => <button type="button" key={item.id} className={`related-card ${kind === 'slide' && id === item.id ? 'is-current' : ''}`} onClick={() => onSelectSlide(item.id)} aria-current={kind === 'slide' && id === item.id ? 'page' : undefined}><SlidePreview page={item} /><span>p.{item.pageNumber} · {item.heading || '見出しなし'}</span></button>)}
          </div></div>
        </div>
        <section className="detail-facts" aria-labelledby="detail-source-title">
          {kind === 'slide' && <div className="detail-group"><h3>このページ</h3><RoleEditor page={page} onSaved={savePage} /><TagEditor page={page} onSaved={savePage} onEditingChange={setEditingTags} /></div>}
          <div className="detail-group"><div className="detail-group-heading"><h3 id="detail-source-title">資料の情報</h3>{!editing && <button type="button" onClick={() => setEditing(true)}>編集</button>}</div>{editing ? <DocumentEditor documentInfo={documentInfo} onCancel={() => setEditing(false)} onSaved={saveDocument} /> : <><dl>
            <dt>作成者</dt><dd><Fact value={documentInfo.authors.join('、')} candidate={documentInfo.authorCandidates?.join('、')} empty="未登録" /></dd>
            <dt>資料区分</dt><dd><Fact value={categoryText(documentInfo.category)} candidate={categoryText(documentInfo.categoryCandidate)} empty="未設定" /></dd>
            <dt>発表年</dt><dd><Fact value={yearText(documentInfo.presentationYear)} candidate={yearText(documentInfo.presentationYearCandidate)} empty="未設定" /></dd>
            {documentInfo.folderPath.length > 0 && <><dt>ディレクトリ</dt><dd>{documentInfo.folderPath.join(' / ')}</dd></>}<dt>登録経路</dt><dd>{documentInfo.origin?.kind === 'google_drive' ? 'Google Drive' : '手動登録'}</dd><dt>登録形式</dt><dd>{documentInfo.format.toUpperCase()}</dd><dt>ファイル名</dt><dd>{documentInfo.fileName}</dd></dl><CandidateConfirmation documentInfo={documentInfo} onSaved={saveDocument} /></>}</div>
          <button type="button" className="source-button" disabled={downloadStatus === 'loading'} onClick={() => { void downloadSource() }}>{downloadStatus === 'loading' ? 'ダウンロードを準備中…' : '元資料全体をダウンロード'}</button>
          {downloadStatus === 'error' && <p className="download-error" role="alert">元資料を取得できませんでした。再試行してください。</p>}
        </section>
      </div>}
    </section>
  </div>
}

function App() {
  const initial = readUrl()
  const [resultType, setResultType] = useState<ResultType>(initial.resultType)
  const [query, setQuery] = useState(initial.query)
  const [draft, setDraft] = useState(initial.query)
  const [filters, setFilters] = useState<SearchFilters>(initial.filters)
  const [facetVersion, setFacetVersion] = useState(0)
  const [slides, setSlides] = useState<Results<PageSummary>>(noResults)
  const [decks, setDecks] = useState<Results<DocumentMatch>>(noResults)
  const [moreStatus, setMoreStatus] = useState<SearchStatus>('ready')
  const [searchStatus, setSearchStatus] = useState<SearchStatus>('loading')
  const [retry, setRetry] = useState(0)
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false)
  const [gridColumns, setGridColumns] = useState({ expanded: 2, collapsed: 3 })
  const [resultsWidth, setResultsWidth] = useState(0)
  const [selected, setSelected] = useState(initial.selected)
  const [selectedType, setSelectedType] = useState(initial.selectedType)
  const [activeTransitionName, setActiveTransitionName] = useState(initial.selected ? `${initial.selectedType}-${initial.selected}` : '')
  const [overlay, setOverlay] = useState(Boolean(history.state?.background))
  const [registrationOpen, setRegistrationOpen] = useState(location.pathname === '/register')
  const [notFound, setNotFound] = useState(isNotFoundRoute)
  const triggerRef = useRef<HTMLElement | null>(null)
  const searchRef = useRef<AbortController | null>(null)
  const scrollRef = useRef({ page: 0, results: 0 })
  const resultScrollRef = useRef<HTMLDivElement>(null)
  const resultsSectionRef = useRef<HTMLElement>(null)

  useEffect(() => {
    const controller = new AbortController()
    searchRef.current = controller
    void Promise.all([
      searchPages(query, filters, 0, pageSize, controller.signal),
      searchDocuments(query, filters, 0, pageSize, controller.signal),
    ]).then(([nextSlides, nextDecks]) => {
      if (controller.signal.aborted) return
      setSlides(firstResults(nextSlides))
      setDecks(firstResults(nextDecks))
      setMoreStatus('ready')
      setSearchStatus('ready')
    }).catch(() => { if (!controller.signal.aborted) setSearchStatus('error') })
    return () => controller.abort()
  }, [query, filters, retry])

  const loadMore = async () => {
    // A new search aborts this controller, so old results are never appended.
    const signal = searchRef.current?.signal
    if (!signal || signal.aborted) return
    setMoreStatus('loading')
    try {
      if (resultType === 'slides') {
        const next = await searchPages(query, filters, slides.offset, pageSize, signal)
        if (!signal.aborted) setSlides((current) => append(current, next, (page) => page.id))
      } else {
        const next = await searchDocuments(query, filters, decks.offset, pageSize, signal)
        if (!signal.aborted) setDecks((current) => append(current, next, (deck) => deck.document.id))
      }
      if (!signal.aborted) setMoreStatus('ready')
    } catch { if (!signal.aborted) setMoreStatus('error') }
  }

  const makeUrl = (next: { resultType?: ResultType; query?: string; filters?: SearchFilters } = {}) => {
    const value = { resultType, query, filters, ...next }
    const params = new URLSearchParams()
    if (value.query.trim()) params.set('q', value.query.trim())
    if (value.resultType !== 'slides') params.set('view', value.resultType)
    filterKeys.forEach((key) => { if (value.filters[key]) params.set(key, value.filters[key]) })
    return `${location.pathname}${params.size ? `?${params}` : ''}`
  }

  const update = (next: { resultType?: ResultType; query?: string; filters?: SearchFilters }) => {
    if (next.resultType) setResultType(next.resultType)
    if (next.query !== undefined) setQuery(next.query)
    if (next.filters) setFilters(next.filters)
    const searchChanged = (next.query !== undefined && next.query !== query) ||
      (next.filters !== undefined && !sameFilters(next.filters, filters))
    if (searchChanged) setSearchStatus('loading')
    else if (next.query !== undefined || next.filters) { setSearchStatus('loading'); setRetry((value) => value + 1) }
    if (next.resultType && next.resultType !== resultType) setMoreStatus('ready')
    resultScrollRef.current?.scrollTo(0, 0)
    history.replaceState(null, '', makeUrl(next))
  }

  useEffect(() => {
    const onPop = () => {
      const state = readUrl()
      const searchChanged = state.query !== query || !sameFilters(state.filters, filters)
      void runViewTransition(() => {
        setRegistrationOpen(location.pathname === '/register')
        setNotFound(isNotFoundRoute())
        setResultType(state.resultType)
        setQuery(state.query)
        setDraft(typeof history.state?.draft === 'string' ? history.state.draft : state.query)
        // Keep the same object so that closing a detail does not search again.
        setFilters((current) => sameFilters(current, state.filters) ? current : state.filters)
        if (searchChanged) setSearchStatus('loading')
        setSelected(state.selected)
        setSelectedType(state.selectedType)
        setOverlay(Boolean(history.state?.background))
      }).then(() => {
        if (state.selected || location.pathname === '/register') return
        requestAnimationFrame(() => {
          resultScrollRef.current?.scrollTo(0, scrollRef.current.results)
          window.scrollTo(0, scrollRef.current.page)
          const target = triggerRef.current?.isConnected ? triggerRef.current : document.querySelector<HTMLButtonElement>('.header-register')
          target?.focus({ preventScroll: true })
        })
      })
    }
    addEventListener('popstate', onPop)
    return () => removeEventListener('popstate', onPop)
  }, [query, filters])

  useEffect(() => {
    const element = resultsSectionRef.current
    if (!element) return
    const observer = new ResizeObserver(() => setResultsWidth(element.clientWidth))
    observer.observe(element)
    return () => observer.disconnect()
  }, [registrationOpen])

  useEffect(() => { if (selected && overlay) { document.body.style.overflow = 'hidden'; return () => { document.body.style.overflow = '' } } }, [selected, overlay])

  const open = (kind: 'slide' | 'deck', id: string) => {
    triggerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    scrollRef.current = { page: window.scrollY, results: resultScrollRef.current?.scrollTop ?? 0 }
    const params = new URLSearchParams(location.search); params.delete('slide'); params.delete('deck'); params.set(kind, id)
    flushSync(() => setActiveTransitionName(`${kind}-${id}`))
    void runViewTransition(() => { history.pushState({ background: location.href }, '', `${location.pathname}?${params}`); setSelected(id); setSelectedType(kind); setOverlay(true) })
  }
  const close = () => {
    if (overlay && history.state?.background) history.back()
    else { const params = new URLSearchParams(location.search); params.delete('slide'); params.delete('deck'); void runViewTransition(() => { history.replaceState(null, '', `${location.pathname}${params.size ? `?${params}` : ''}`); setSelected(''); setOverlay(false) }) }
  }
  const selectRelated = (id: string) => {
    const params = new URLSearchParams(location.search); params.delete('deck'); params.set('slide', id)
    flushSync(() => setActiveTransitionName(`slide-${id}`))
    void runViewTransition(() => { history.replaceState(history.state, '', `${location.pathname}?${params}`); setSelected(id); setSelectedType('slide') })
  }
  const fallbackToDeck = (id: string) => {
    const params = new URLSearchParams(location.search); params.delete('slide')
    history.replaceState(history.state, '', `${location.pathname}?${params}`)
    setSelected(id); setSelectedType('deck')
  }
  // Edited cards change in place, so the list keeps its order and scroll position.
  const applySavedPage = (saved: Page) => {
    const replace = (page: PageSummary) => page.id === saved.id ? saved : page
    setSlides((current) => ({ ...current, items: current.items.map(replace) }))
    setDecks((current) => ({ ...current, items: current.items.map((deck) => ({ ...deck, page: replace(deck.page) })) }))
    setFacetVersion((value) => value + 1)
  }
  const applySavedDocument = (saved: DocumentDetail) => {
    const replace = (page: PageSummary) => page.documentId === saved.id ? { ...page, document: saved } : page
    setSlides((current) => ({ ...current, items: current.items.map(replace) }))
    setDecks((current) => ({ ...current, items: current.items.map((deck) => ({ ...deck, document: deck.document.id === saved.id ? saved : deck.document, page: replace(deck.page) })) }))
    setFacetVersion((value) => value + 1)
  }
  const openRegistration = () => {
    triggerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    scrollRef.current = { page: window.scrollY, results: resultScrollRef.current?.scrollTop ?? 0 }
    history.replaceState({ ...(history.state ?? {}), draft }, '', location.href)
    history.pushState({ registrationBackground: location.href }, '', '/register')
    setRegistrationOpen(true)
  }
  const closeRegistration = () => {
    if (history.state?.registrationBackground) history.back()
    else { const params = new URLSearchParams(location.search); params.delete('slide'); params.delete('deck'); history.replaceState(null, '', `/${params.size ? `?${params}` : ''}`); setSelected(''); setOverlay(false); setRegistrationOpen(false) }
  }
  const showRegisteredInLibrary = () => {
    history.replaceState(null, '', '/?view=decks')
    setRegistrationOpen(false)
    setSelected('')
    setOverlay(false)
    setResultType('decks')
    setQuery('')
    setDraft('')
    setFilters(emptyFilters)
    setSearchStatus('loading')
    setRetry((value) => value + 1)
  }
  const openRegisteredDocument = (id: string) => {
    history.replaceState(null, '', `/?view=decks&deck=${encodeURIComponent(id)}`)
    setRegistrationOpen(false)
    setSelected(id)
    setSelectedType('deck')
    setOverlay(false)
    setResultType('decks')
    setQuery('')
    setDraft('')
    setFilters(emptyFilters)
    setSearchStatus('loading')
    setRetry((value) => value + 1)
  }

  const results = resultType === 'slides' ? slides : decks
  const remaining = results.total - results.offset
  const activeFilters = (Object.entries(filters) as [keyof SearchFilters, string][]).filter(([, value]) => value)
  const maxColumns = resultsWidth ? Math.max(1, Math.min(4, Math.floor((resultsWidth + 23) / 263))) : 4
  const preferredColumns = sidebarCollapsed ? gridColumns.collapsed : gridColumns.expanded
  const effectiveColumns = Math.min(preferredColumns, maxColumns)
  const gridStyle = { '--grid-columns': effectiveColumns } as CSSProperties

  if (notFound) return <NotFoundPage />
  if (registrationOpen) return <RegistrationPage onBack={closeRegistration} onCompleteBack={showRegisteredInLibrary} onOpenDocument={openRegisteredDocument} onRegistered={() => { setFacetVersion((value) => value + 1); setRetry((value) => value + 1) }} />

  return <>
    <div className="app-shell" inert={Boolean(selected)}>
      <header className="site-header"><Brand /><button type="button" className="header-register" onClick={openRegistration}>資料を登録</button></header>
      <main className={`library${sidebarCollapsed ? ' library--sidebar-collapsed' : ''}`}>
        <div className="search-area"><form className="search-form" role="search" onSubmit={(event) => { event.preventDefault(); update({ query: draft }) }}>
          <label htmlFor="library-query" className="sr-only">内容・作成者・資料名を検索</label>
          <input id="library-query" value={draft} onChange={(event) => setDraft(event.target.value)} placeholder="スライドの内容・作成者・資料名を検索" />
          <button type="submit">検索</button>
        </form></div>
        <div className="results-frame">
          <aside className={`filter-sidebar${sidebarCollapsed ? ' filter-sidebar--collapsed' : ''}`} aria-label="絞り込み">
            <button type="button" className="sidebar-toggle" aria-label={sidebarCollapsed ? 'フィルタを開く' : 'フィルタを閉じる'} aria-expanded={!sidebarCollapsed} onClick={() => setSidebarCollapsed((value) => !value)}>{sidebarCollapsed ? 'フィルタ ›' : 'フィルタ ‹'}</button>
            {!sidebarCollapsed && <FilterPanel filters={filters} version={facetVersion} onChange={(next) => update({ filters: next })} />}
          </aside>
          <section ref={resultsSectionRef} className="results-section" aria-label="検索結果">
            <div className="results-toolbar">
              <div className="result-tabs" role="tablist" aria-label="検索結果の種類">
                <button type="button" role="tab" aria-selected={resultType === 'slides'} onClick={() => update({ resultType: 'slides' })}>スライド {searchStatus === 'ready' && <span>{slides.total}</span>}</button>
                <button type="button" role="tab" aria-selected={resultType === 'decks'} onClick={() => update({ resultType: 'decks' })}>発表資料 {searchStatus === 'ready' && <span>{decks.total}</span>}</button>
              </div>
              <div className="results-actions">{maxColumns >= 2 && <div className="column-switch" role="group" aria-label="グリッドの列数">{([2, 3, 4] as const).map((count) => <button key={count} type="button" aria-label={`${count}列表示`} aria-pressed={effectiveColumns === count} disabled={count > maxColumns} onClick={() => setGridColumns((current) => ({ ...current, [sidebarCollapsed ? 'collapsed' : 'expanded']: count }))}>{count}</button>)}</div>}</div>
            </div>
            {activeFilters.length > 0 && <div className="active-row">{activeFilters.map(([key, value]) => <button key={key} type="button" onClick={() => update({ filters: { ...filters, [key]: '' } })}>{filterLabels[key]}: {filterText(key, value)} <span aria-hidden="true">×</span></button>)}<button type="button" className="clear-button" onClick={() => update({ filters: emptyFilters })}>条件を解除</button></div>}
            <div ref={resultScrollRef} className="result-scroll" role="region" aria-label="検索結果の一覧" aria-busy={searchStatus === 'loading'} tabIndex={0}>
              {searchStatus === 'loading' ? <SearchSkeleton gridStyle={gridStyle} /> : searchStatus === 'error' ? <SearchMessage kind="error" onRetry={() => { setSearchStatus('loading'); setRetry((value) => value + 1) }} /> : results.items.length ? <>
                <div className="result-grid" style={gridStyle}>
                  {resultType === 'slides' ? slides.items.map((page) => <ResultCard key={page.id} page={page} activeTransitionName={activeTransitionName} onClick={() => open('slide', page.id)} />) : decks.items.map((deck) => <ResultCard key={deck.document.id} deck={deck} activeTransitionName={activeTransitionName} onClick={() => open('deck', deck.document.id)} />)}
                </div>
                {moreStatus === 'error' && <p className="load-more-error" role="alert">続きを取得できませんでした。もう一度お試しください。</p>}
                {remaining > 0 && <button type="button" className="load-more" disabled={moreStatus === 'loading'} onClick={() => { void loadMore() }}>{moreStatus === 'loading' ? '読み込み中…' : `さらに表示 · ${Math.min(pageSize, remaining)}件`}</button>}
              </> : <SearchMessage kind="empty" />}
            </div>
          </section>
        </div>
      </main>
    </div>
    {selected && <Detail key={`${selectedType}-${selected}`} id={selected} kind={selectedType} overlay={overlay} onClose={close} onSelectSlide={selectRelated} onMissing={() => setNotFound(true)} onFallbackDeck={fallbackToDeck} onPageSaved={applySavedPage} onDocumentSaved={applySavedDocument} />}
  </>
}

export default App
