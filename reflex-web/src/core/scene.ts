/* Scene state for the reflex-web viewer — the Bloom-style working set.
 *
 * Pure logic, no DOM: viewer.ts feeds it canvas indices and renders the
 * results. The baked layout stays canonical; this layer only decides which
 * nodes are in the scene, highlighted, pinned, or hidden.
 */

export type SceneMode =
  | 'replace'
  | 'add'
  | 'intersect'
  | 'subtract'
  | 'highlight'
  | 'off'

export const SCENE_MODES: readonly SceneMode[] = [
  'replace',
  'add',
  'intersect',
  'subtract',
  'highlight',
  'off',
]

const UNDO_CAP = 20

export class SceneStore {
  /** Working set — accumulates across Add/Intersect/Subtract queries. */
  readonly scene = new Set<number>()
  /** Spotlight set — what the renderer dims everything else against. */
  readonly highlighted = new Set<number>()
  /** Pinned nodes survive Replace and are never subtracted. */
  readonly pinned = new Set<number>()
  /** Hidden nodes are excluded from scene/highlight and the view graph. */
  readonly hidden = new Set<number>()
  mode: SceneMode = 'replace'

  /** Optional change hook — state.ts wires this to the store's notify so
   *  reactive subscribers see scene mutations. Framework-free: a plain
   *  callback, no imports. */
  onChange?: () => void

  private undoStack: number[][] = []

  private changed() {
    this.onChange?.()
  }

  /** Apply query hits under the current mode. Returns nodes actually used
   *  (hidden hits are dropped). */
  apply(hits: Iterable<number>): number[] {
    const usable = [...new Set(hits)].filter((id) => !this.hidden.has(id))
    if (this.mode === 'off' || !usable.length) return usable
    this.pushUndo()
    switch (this.mode) {
      case 'replace':
        this.scene.clear()
        for (const id of usable) this.scene.add(id)
        for (const id of this.pinned) this.scene.add(id)
        break
      case 'add':
        for (const id of usable) this.scene.add(id)
        break
      case 'intersect': {
        const keep = new Set(usable)
        for (const id of [...this.scene])
          if (!keep.has(id) && !this.pinned.has(id)) this.scene.delete(id)
        break
      }
      case 'subtract':
        for (const id of usable)
          if (!this.pinned.has(id)) this.scene.delete(id)
        break
      case 'highlight':
        // scene untouched — only the spotlight moves
        this.highlighted.clear()
        for (const id of usable) this.highlighted.add(id)
        this.changed()
        return usable
    }
    this.highlighted.clear()
    for (const id of this.scene) this.highlighted.add(id)
    this.changed()
    return usable
  }

  pin(id: number) {
    this.pinned.add(id)
    this.scene.add(id)
    this.highlighted.add(id)
    this.changed()
  }

  unpin(id: number) {
    this.pinned.delete(id)
    this.changed()
  }

  hide(id: number) {
    this.hidden.add(id)
    this.scene.delete(id)
    this.highlighted.delete(id)
    this.pinned.delete(id)
    this.changed()
  }

  unhideAll() {
    this.hidden.clear()
    this.changed()
  }

  clear() {
    if (!this.scene.size && !this.highlighted.size) return
    this.pushUndo()
    this.scene.clear()
    this.highlighted.clear()
    this.changed()
  }

  undo() {
    const prev = this.undoStack.pop()
    if (!prev) return false
    this.scene.clear()
    for (const id of prev) this.scene.add(id)
    this.highlighted.clear()
    for (const id of this.scene) this.highlighted.add(id)
    this.changed()
    return true
  }

  get canUndo(): boolean {
    return this.undoStack.length > 0
  }

  private pushUndo() {
    this.undoStack.push([...this.scene])
    if (this.undoStack.length > UNDO_CAP) this.undoStack.shift()
  }
}
