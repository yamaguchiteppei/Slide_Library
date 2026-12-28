import { useEffect, useState } from 'react'
import { getFacets, type FacetField, type FacetList, type SearchFilters } from './libraryApi'
import { categoryLabels, roleLabels } from './metadata'

function FacetSelect({ field, label, value, format = (item) => item, includeRoleCandidates = false, version, onChange }: {
  field: FacetField
  label: string
  value: string
  format?: (value: string) => string
  includeRoleCandidates?: boolean
  version: number
  onChange: (value: string) => void
}) {
  const [facets, setFacets] = useState<FacetList | null>(null)
  const [search, setSearch] = useState('')
  const [failed, setFailed] = useState(false)
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      getFacets(field, search, includeRoleCandidates, controller.signal).then((result) => {
        if (controller.signal.aborted) return
        setFacets(result)
        setFailed(false)
      }).catch(() => { if (!controller.signal.aborted) setFailed(true) })
    }, search ? 250 : 0)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [field, search, includeRoleCandidates, version, retry])

  const items = facets?.items ?? []
  const partial = facets !== null && facets.total > items.length
  return <div className="filter-field">
    <label><span className="sr-only">{label}</span><select value={value} onChange={(event) => onChange(event.target.value)}>
      <option value="">{label}</option>
      {value && !items.some((item) => String(item.value) === value) && <option value={value}>{format(value)}</option>}
      {items.map((item) => <option key={item.value} value={String(item.value)}>{format(String(item.value))}（{item.count}）</option>)}
    </select></label>
    {(partial || search) && <input className="filter-search" type="search" value={search} aria-label={`${label}の候補を検索`} placeholder={partial ? `候補${facets.total}件から検索` : '候補を検索'} onChange={(event) => setSearch(event.target.value)} />}
    {failed && <p className="filter-error" role="alert">候補を取得できませんでした。<button type="button" onClick={() => setRetry((count) => count + 1)}>再試行</button></p>}
  </div>
}

export function FilterPanel({ filters, version, onChange }: {
  filters: SearchFilters
  version: number
  onChange: (next: SearchFilters) => void
}) {
  const set = (key: keyof SearchFilters) => (value: string) => onChange({ ...filters, [key]: value })
  return <div className="filter-controls">
    <FacetSelect field="slideRoles" label="ページの役割" value={filters.slideRole} format={(value) => roleLabels[value] ?? value} includeRoleCandidates={!filters.confirmedRole} version={version} onChange={set('slideRole')} />
    <label className="filter-check"><input type="checkbox" checked={!filters.confirmedRole} onChange={(event) => set('confirmedRole')(event.target.checked ? '' : '1')} /> 見出しから推定した役割も含める</label>
    <FacetSelect field="categories" label="資料区分" value={filters.category} format={(value) => categoryLabels[value] ?? value} version={version} onChange={set('category')} />
    <FacetSelect field="presentationYears" label="発表年" value={filters.presentationYear} format={(value) => `${value}年`} version={version} onChange={set('presentationYear')} />
    <FacetSelect field="folders" label="ディレクトリ" value={filters.folderPath} format={(value) => value.split('/').join(' / ')} version={version} onChange={set('folderPath')} />
    <FacetSelect field="authors" label="作成者" value={filters.author} version={version} onChange={set('author')} />
    <FacetSelect field="tags" label="タグ" value={filters.tag} version={version} onChange={set('tag')} />
  </div>
}
