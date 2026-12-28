import type { Permission, Preview } from '../../services/iam'
import { groupPermissions, permissionLabel } from './permissionGroups'

export type Direction = 'all' | 'added' | 'removed'
interface Item { code: string; label: string }
interface Row {
  path: string
  label: string
  added: Item[]
  removed: Item[]
  transition?: { before: Item; after: Item }
}
interface Section { key: string; label: string; rows: Row[]; added: number; removed: number }

// Use the server's effective diff, not a new comparison of the selected roles.
export function previewChanges(
  catalog: Permission[], preview: Pick<Preview, 'added' | 'removed'>, direction: Direction, query: string,
) {
  const added = new Set(preview.added)
  const removed = new Set(preview.removed)
  const sections = new Map<string, Section>()
  const needle = query.trim().toLowerCase()
  const matches = (text: string) => text.toLowerCase().includes(needle)
  function include(key: string, label: string, row: Row) {
    if (!row.added.length && !row.removed.length) return
    const section: Section = sections.get(key) ?? { key, label, rows: [], added: 0, removed: 0 }
    section.added += row.added.length
    section.removed += row.removed.length
    const { before, after } = row.transition ?? {}
    if (before && after) {
      row.added = row.added.filter(item => item !== after)
      row.removed = row.removed.filter(item => item !== before)
    }
    section.rows.push(row)
    sections.set(key, section)
  }
  for (const page of groupPermissions(catalog)) {
    const row: Row = { path: page.path, label: page.label, added: [], removed: [] }
    const matchPage = matches(page.label) || matches(page.sectionName)
    let before: Item | undefined
    let after: Item | undefined
    for (const item of page.items) {
      const plus = added.delete(item.code)
      const minus = removed.delete(item.code)
      if (!plus && !minus) continue
      const entry = { code: item.code, label: permissionLabel(page, item) }
      if (page.summary && page.full && (entry.code === page.full || entry.code === page.summary)) {
        if (minus) before = entry
        if (plus) after = entry
      }
      if (!matchPage && ![entry.code, entry.label, item.name].some(matches)) continue
      if (plus && direction !== 'removed') row.added.push(entry)
      if (minus && direction !== 'added') row.removed.push(entry)
    }
    // Show both sides for context, but count only matching grants in each direction.
    if (before && after && before.code !== after.code && (row.removed.includes(before) || row.added.includes(after))) {
      row.transition = { before, after }
    }
    include(page.sectionKey, page.sectionName, row)
  }
  const label = '未收录权限'
  const unknown = (codes: Set<string>) => [...codes].filter(code => matches(label) || matches(code))
    .map(code => ({ code, label: code }))
  include('unknown', label, {
    path: 'unknown', label: '权限编码',
    added: direction === 'removed' ? [] : unknown(added),
    removed: direction === 'added' ? [] : unknown(removed),
  })
  return [...sections.values()]
}
