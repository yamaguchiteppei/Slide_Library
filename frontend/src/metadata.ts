// Keep these values in step with backend/app/metadata.py and role_inference.py.
export const categoryLabels: Record<string, string> = {
  paper_reading: '論文読み会', research_presentation: '研究発表', other: 'その他',
}

export const roleLabels: Record<string, string> = {
  title: '表紙', overview: '概要', background: '背景', related_work: '関連研究', objective: '目的',
  method: '提案手法', experiment: '実験', result: '結果', conclusion: 'まとめ', other: 'その他',
}

export const minYear = 1900
export const maxYear = 2100

export function splitLines(value: string) {
  return value.split(/\r?\n/).map((item) => item.trim()).filter(Boolean)
}

/** Finds 2025 in names such as "20251126_発表.pdf". It is only a suggestion. */
export function yearFromFilename(filename: string): { text: string; year: string } | null {
  const match = filename.match(/(?<!\d)((?:19|20)\d{2})(?:(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))?(?!\d)/)
  return match ? { text: match[0], year: match[1] } : null
}
