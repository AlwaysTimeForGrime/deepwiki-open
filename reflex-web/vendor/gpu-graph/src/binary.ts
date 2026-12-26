/**
 * The column layout shared by the ``.ggraph`` and ``.ggtile`` files: a fixed
 * little-endian u32 header followed by typed-array columns, each padded to
 * four bytes so the decoder can view them in place without copying.
 *
 * Internal: the two formats build on these helpers, and neither format's bytes
 * depend on anything here beyond what each file's own layout comment states.
 */

export type TypedColumn = Uint8Array | Uint8ClampedArray | Uint16Array | Uint32Array | Float32Array;

export interface ColumnConstructor<T extends TypedColumn> {
  new (buffer: ArrayBufferLike, byteOffset: number, length: number): T;
  readonly BYTES_PER_ELEMENT: number;
}

export function align4(value: number): number {
  // Arithmetic, not bit masks: a column of 2 GiB or more would overflow a
  // 32-bit mask and wrap the offset negative.
  return Math.ceil(value / 4) * 4;
}

export function assertLength(name: string, actual: number, expected: number): void {
  if (actual !== expected) {
    throw new RangeError(`${name} has ${actual} values, expected ${expected}.`);
  }
}

/** Write ``magic`` then each u32 of ``fields`` from byte 0 of ``buffer``. */
export function writeHeader(buffer: ArrayBuffer, magic: number, fields: readonly number[]): void {
  const header = new DataView(buffer);
  header.setUint32(0, magic, true);
  fields.forEach((value, index) => header.setUint32(4 + index * 4, value, true));
}

/** Returns ``column(Type, length)``: a typed view on ``buffer`` at the next
 *  aligned offset, starting at ``offset``. Fill it with ``.set``. */
export function columnWriter(buffer: ArrayBuffer, offset: number) {
  let cursor = offset;
  return <T extends TypedColumn>(Make: ColumnConstructor<T>, length: number): T => {
    const view = new Make(buffer, cursor, length);
    cursor += align4(view.byteLength);
    return view;
  };
}

export interface HeaderSpec {
  /** Name used in error messages, such as ``.ggraph``. */
  name: string;
  magic: number;
  version: number;
  headerBytes: number;
}

export interface OpenedFile {
  buffer: ArrayBufferLike;
  /** Byte offset of the file in ``buffer``. */
  base: number;
  /** Byte offset one past the file's last byte in ``buffer``. */
  end: number;
  /** The header's u32 fields after magic and version. */
  fields: number[];
}

/** Check a file's length, magic and version, and read its remaining header
 *  fields. Copies once if the bytes are not 4-byte aligned, because typed
 *  views need that. */
export function openFile(source: ArrayBuffer | Uint8Array, spec: HeaderSpec): OpenedFile {
  const bytes = source instanceof Uint8Array ? source : new Uint8Array(source);
  const aligned = bytes.byteOffset % 4 === 0 ? bytes : new Uint8Array(bytes);
  if (aligned.byteLength < spec.headerBytes) {
    throw new RangeError(`Not a ${spec.name} file: shorter than its header.`);
  }
  const header = new DataView(aligned.buffer, aligned.byteOffset, spec.headerBytes);
  if (header.getUint32(0, true) !== spec.magic) {
    throw new RangeError(`Not a ${spec.name} file: bad magic number.`);
  }
  const version = header.getUint32(4, true);
  if (version !== spec.version) {
    throw new RangeError(`Unsupported ${spec.name} version ${version}.`);
  }
  const fields: number[] = [];
  for (let offset = 8; offset < spec.headerBytes; offset += 4) {
    fields.push(header.getUint32(offset, true));
  }
  return {
    buffer: aligned.buffer,
    base: aligned.byteOffset,
    end: aligned.byteOffset + aligned.byteLength,
    fields,
  };
}

/** Returns ``take(Type, length)``: the next aligned column of an opened file
 *  as a view, starting just past its header. Throws when the file ends
 *  first. */
export function columnReader(file: OpenedFile, headerBytes: number, name: string) {
  let cursor = file.base + headerBytes;
  return <T extends TypedColumn>(Make: ColumnConstructor<T>, length: number): T => {
    const byteLength = length * Make.BYTES_PER_ELEMENT;
    if (cursor + byteLength > file.end) throw new RangeError(`${name} file is truncated.`);
    const view = new Make(file.buffer, cursor, length);
    cursor += align4(byteLength);
    return view;
  };
}

export interface EncodedLabels {
  encoded: Uint8Array[];
  byteCount: number;
}

/** UTF-8 encode labels, ``null`` as the empty string ("no label"). */
export function encodeLabels(labels: ReadonlyArray<string | null>): EncodedLabels {
  const encoder = new TextEncoder();
  const encoded = labels.map((label) => encoder.encode(label ?? ""));
  const byteCount = encoded.reduce((total, bytes) => total + bytes.length, 0);
  return { encoded, byteCount };
}

/** Bytes the label columns take: ``n + 1`` u32 offsets and the padded text. */
export function labelColumnsBytes(labels: EncodedLabels): number {
  return (labels.encoded.length + 1) * 4 + align4(labels.byteCount);
}

/** Write the u32 offsets column, then the UTF-8 bytes column. */
export function writeLabels(
  column: ReturnType<typeof columnWriter>,
  labels: EncodedLabels,
): void {
  const n = labels.encoded.length;
  const offsets = column(Uint32Array, n + 1);
  for (let index = 0; index < n; index += 1) {
    offsets[index + 1] = offsets[index] + labels.encoded[index].length;
  }
  const bytes = column(Uint8Array, labels.byteCount);
  let cursor = 0;
  for (const label of labels.encoded) {
    bytes.set(label, cursor);
    cursor += label.length;
  }
}

/** Read the columns ``writeLabels`` wrote. Labels decode lazily, one per
 *  call; an empty label reads as ``null``. */
export function readLabels(
  take: ReturnType<typeof columnReader>,
  n: number,
  name: string,
): (index: number) => string | null {
  const offsets = take(Uint32Array, n + 1);
  for (let index = 0; index < n; index += 1) {
    if (offsets[index] > offsets[index + 1]) {
      throw new RangeError(`${name} label offsets decrease at node ${index}.`);
    }
  }
  const bytes = take(Uint8Array, offsets[n]);
  const decoder = new TextDecoder();
  return (index: number) => {
    const start = offsets[index];
    const stop = offsets[index + 1];
    if (stop <= start) return null;
    return decoder.decode(bytes.subarray(start, stop));
  };
}

/** Flag bits for the optional columns, the same in both formats. */
export const FLAG_RADII = 1;
export const FLAG_COLORS = 2;
export const FLAG_CATEGORIES = 4;
export const FLAG_LABELS = 8;

/** The per-node columns both formats open with, in file order. */
export interface NodeColumns {
  ids: ArrayLike<number>;
  positions: ArrayLike<number>;
  lodRank: ArrayLike<number>;
  radii?: ArrayLike<number>;
  colors?: ArrayLike<number>;
  categories?: ArrayLike<number>;
}

export interface DecodedNodeColumns {
  ids: Uint32Array;
  positions: Float32Array;
  lodRank: Uint32Array;
  radii?: Float32Array;
  colors?: Uint8ClampedArray;
  categories?: Uint16Array;
}

/** Check each node column's length against ``n`` nodes. */
export function assertNodeColumns(nodes: NodeColumns, n: number): void {
  assertLength("ids", nodes.ids.length, n);
  assertLength("positions", nodes.positions.length, n * 2);
  assertLength("lodRank", nodes.lodRank.length, n);
  if (nodes.radii) assertLength("radii", nodes.radii.length, n);
  if (nodes.colors) assertLength("colors", nodes.colors.length, n * 4);
  if (nodes.categories) assertLength("categories", nodes.categories.length, n);
}

/** The optional-column flags for ``nodes``, and the bytes its columns take. */
export function nodeColumnsLayout(nodes: NodeColumns, n: number): { flags: number; bytes: number } {
  let flags = 0;
  let bytes = n * 4 + n * 8 + n * 4;
  if (nodes.radii) {
    flags |= FLAG_RADII;
    bytes += n * 4;
  }
  if (nodes.colors) {
    flags |= FLAG_COLORS;
    bytes += n * 4;
  }
  if (nodes.categories) {
    flags |= FLAG_CATEGORIES;
    bytes += align4(n * 2);
  }
  return { flags, bytes };
}

export function writeNodeColumns(
  column: ReturnType<typeof columnWriter>,
  nodes: NodeColumns,
  n: number,
): void {
  column(Uint32Array, n).set(nodes.ids);
  column(Float32Array, n * 2).set(nodes.positions);
  column(Uint32Array, n).set(nodes.lodRank);
  if (nodes.radii) column(Float32Array, n).set(nodes.radii);
  if (nodes.colors) column(Uint8Array, n * 4).set(nodes.colors);
  if (nodes.categories) column(Uint16Array, n).set(nodes.categories);
}

export function readNodeColumns(
  take: ReturnType<typeof columnReader>,
  n: number,
  flags: number,
): DecodedNodeColumns {
  return {
    ids: take(Uint32Array, n),
    positions: take(Float32Array, n * 2),
    lodRank: take(Uint32Array, n),
    radii: flags & FLAG_RADII ? take(Float32Array, n) : undefined,
    colors: flags & FLAG_COLORS ? take(Uint8ClampedArray, n * 4) : undefined,
    categories: flags & FLAG_CATEGORIES ? take(Uint16Array, n) : undefined,
  };
}
