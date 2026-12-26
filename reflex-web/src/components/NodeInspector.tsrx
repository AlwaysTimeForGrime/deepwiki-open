import type { GraphNodeData } from '../graph/types'

const SKIP_PROPS = new Set([
  'key',
  'x',
  'y',
  'size',
  'color',
  'label',
  'rawLabel',
  'group',
  'path',
])

function fmt(v: unknown): string {
  if (typeof v === 'number') {
    return Number.isInteger(v) ? String(v) : v.toPrecision(4)
  }
  return String(v)
}

export function NodeInspector({
  node,
  onClose,
}: {
  node: GraphNodeData | null
  onClose: () => void
}) @{
  const entries = node
    ? Object.entries(node).filter(
        ([k, v]) => !SKIP_PROPS.has(k) && v !== undefined && v !== null,
      )
    : []

  <>
    <style>
      .inspector {
        position: absolute;
        top: 8px;
        right: 8px;
        width: 300px;
        max-height: calc(100% - 16px);
        overflow: auto;
        background: #1c1c1cd9;
        color: #ddd;
        border-radius: 6px;
        font: 11px monospace;
        z-index: 10;
        display: flex;
        flex-direction: column;
      }
      .inspector-head {
        display: flex;
        align-items: flex-start;
        justify-content: space-between;
        gap: 8px;
        padding: 8px 10px 4px;
      }
      .inspector-kind {
        color: #8ab4f8;
        font-size: 10px;
        text-transform: uppercase;
        letter-spacing: 0.05em;
      }
      .inspector-name {
        font-size: 12px;
        word-break: break-all;
      }
      .inspector-close {
        background: none;
        border: none;
        color: #888;
        font-size: 14px;
        cursor: pointer;
        padding: 0 2px;
      }
      .inspector-close:hover {
        color: #fff;
      }
      .inspector-path {
        padding: 0 10px 6px;
        color: #999;
        word-break: break-all;
        border-bottom: 1px solid #333;
      }
      .prop-row {
        display: flex;
        justify-content: space-between;
        gap: 10px;
        padding: 2px 10px;
      }
      .prop-row:nth-child(odd) {
        background: #ffffff08;
      }
      .prop-key {
        color: #8ab4f8;
        flex-shrink: 0;
      }
      .prop-val {
        color: #ccc;
        text-align: right;
        word-break: break-all;
      }
    </style>
    @if (node) {
      <div className="inspector">
        <div className="inspector-head">
          <div>
            <div className="inspector-kind">{node.group}</div>
            <div className="inspector-name">{node.label}</div>
          </div>
          <button
            className="inspector-close"
            aria-label="close inspector"
            onClick={onClose}
          >
            ×
          </button>
        </div>
        @if (node.path) {
          <div className="inspector-path">{node.path}</div>
        }
        <div>
          @for (const [k, v] of entries; key k) {
            <div className="prop-row">
              <span className="prop-key">{k}</span>
              <span className="prop-val">{fmt(v)}</span>
            </div>
          }
        </div>
      </div>
    }
  </>
}
