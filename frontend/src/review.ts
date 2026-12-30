export type Source = { page: number; bbox: [number, number, number, number] }
export type Block = { id: string; kind: string; text: string | null; cells: string[][] | null;
  sources: Source[]; asset: { sha256: string; media_type: string } | null; reason: string | null; label: string | null;
  folio?: string | null; annotation?: string | null; caption_for?: string | null }
export type Proposal = {engine:string; version:string; kind:string; text:string; source:Source; confidence:number|null}
export type Page = { number: number; excluded: boolean; width: number; height: number; blocks: Block[]; note_groups: string[][];
  proposals: Proposal[]; ocr_issues: {index:number;reason:string}[]; review_blocks: string[];
  margin_numbers: string[]; omissions: {source: Source; reason: string}[] }
export type PageSummary = { number: number; width: number; height: number; fallback: boolean; excluded: boolean;
  corrected: boolean; omitted: boolean; has_image: boolean; needs_review: boolean; ocr_issues: boolean }
export type OutlineEntry = { title: string; level: number; source: Source; target: string }
export type Book = { revision: string; parent_revision: string | null; pages: PageSummary[]; outline: OutlineEntry[] }

// A click already positions the other pane at a specific block. Keep it as a
// new alignment point instead of feeding the resulting scroll back to the click.
const located = new WeakMap<Element, number>()
export function tookRegionJump(pane: HTMLElement) {
  const top = located.get(pane)
  located.delete(pane)
  return top === pane.scrollTop
}

// The preview is a content-sized iframe. Scroll the containing pane, never the iframe's
// document or the workbench around it. On stacked layouts bring the destination into view.
export function revealRegion(element: Element, paneOnly = false) {
  const frame = element.ownerDocument.defaultView?.frameElement
  const pane = (frame ?? element).closest<HTMLElement>('.panel-body')
  if (!pane || !pane.clientHeight || (!paneOnly && window.matchMedia('(max-width: 720px)').matches)) {
    if (!paneOnly) {
      element.scrollIntoView({block: 'center', inline: 'nearest'})
      if (pane) located.set(pane, pane.scrollTop)
    }
    return
  }
  const bounds = element.getBoundingClientRect()
  const host = pane.getBoundingClientRect()
  const parent = frame?.getBoundingClientRect()
  const y = bounds.top + (parent?.top ?? 0) - host.top
  const x = bounds.left + (parent?.left ?? 0) - host.left
  pane.scrollTop += y - Math.max(16, (pane.clientHeight - bounds.height) / 2)
  located.set(pane, pane.scrollTop)
  if (x < 0 || x + bounds.width > pane.clientWidth) {
    pane.scrollLeft += x - (pane.clientWidth - bounds.width) / 2
  }
}
