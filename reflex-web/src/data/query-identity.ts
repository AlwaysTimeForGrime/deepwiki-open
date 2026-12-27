/** Convert a complete service path without inventing edges across missing hops. */
export function resolveServicePath(
  path: readonly string[],
  index: ReadonlyMap<string, number>,
  start: number,
  end: number,
): number[] | null {
  const dense: number[] = []
  for (const key of path) {
    const id = index.get(key)
    if (id === undefined) return null
    dense.push(id)
  }
  return dense.length && dense[0] === start && dense.at(-1) === end ? dense : null
}
