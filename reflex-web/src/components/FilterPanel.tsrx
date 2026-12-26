interface Preset {
  id: string
  label: string
}

interface FilterPanelProps {
  nodeGroups: string[]
  edgeTypes: string[]
  nodeColors: Record<string, string>
  edgeColors: Record<string, string>
  hiddenNodes: ReadonlySet<string>
  hiddenEdges: ReadonlySet<string>
  presets: Preset[]
  activePreset: string | null
  onPreset: (id: string) => void
  onToggleNode: (group: string) => void
  onToggleEdge: (type: string) => void
  onAll: () => void
  onNone: () => void
  colorModes: Preset[]
  colorMode: string
  onColorMode: (id: string) => void
  snapshots: Preset[]
  activeSnapshot: string | null
  onSnapshot: (id: string) => void
}

export function FilterPanel({
  nodeGroups,
  edgeTypes,
  nodeColors,
  edgeColors,
  hiddenNodes,
  hiddenEdges,
  presets,
  activePreset,
  onPreset,
  onToggleNode,
  onToggleEdge,
  onAll,
  onNone,
  colorModes,
  colorMode,
  onColorMode,
  snapshots,
  activeSnapshot,
  onSnapshot,
}: FilterPanelProps) @{
  <>
    <style>
      .panel {
        position: absolute;
        top: 8px;
        left: 8px;
        background: #1c1c1cd9;
        color: #ddd;
        padding: 8px 10px;
        font: 11px monospace;
        z-index: 10;
        max-height: 90vh;
        overflow: auto;
        border-radius: 6px;
        user-select: none;
      }
      .panel h4 {
        margin: 6px 0 3px;
        color: #aaa;
        font-weight: normal;
      }
      .frow {
        display: flex;
        align-items: center;
        gap: 5px;
        white-space: nowrap;
        cursor: pointer;
      }
      .frow .grow {
        flex: 1;
      }
      .swatch {
        width: 9px;
        height: 9px;
        border-radius: 2px;
        flex-shrink: 0;
        border: 1px solid #ffffff33;
      }
      .frow input {
        margin: 0;
      }
      .buttons {
        display: flex;
        gap: 6px;
        margin-top: 8px;
      }
      .buttons button {
        background: #2a2a2a;
        color: #ddd;
        border: 1px solid #444;
        border-radius: 4px;
        font: 11px monospace;
        padding: 3px 8px;
        cursor: pointer;
      }
      .buttons button:hover {
        background: #3a3a3a;
      }
      .presets {
        display: flex;
        flex-wrap: wrap;
        gap: 4px;
        margin-bottom: 6px;
      }
      .preset {
        background: #2a2a2a;
        color: #bbb;
        border: 1px solid #444;
        border-radius: 10px;
        font: 10px monospace;
        padding: 2px 8px;
        cursor: pointer;
      }
      .preset:hover {
        background: #3a3a3a;
        color: #eee;
      }
      .preset.active {
        background: #4a6fa5;
        border-color: #6b93c4;
        color: #fff;
      }
      .view-row {
        display: flex;
        align-items: center;
        gap: 6px;
        margin: 4px 0;
        font-size: 10px;
        color: #999;
      }
      .view-row select {
        flex: 1;
        min-width: 0;
        background: #2a2a2a;
        color: #ddd;
        border: 1px solid #444;
        border-radius: 4px;
        font: 10px monospace;
        padding: 2px 4px;
      }
      .pages {
        display: flex;
        gap: 4px;
        margin-bottom: 8px;
      }
      .page {
        flex: 1;
        text-align: center;
        background: #2a2a2a;
        color: #bbb;
        border: 1px solid #444;
        border-radius: 4px;
        font: 10px monospace;
        padding: 3px 4px;
        text-decoration: none;
      }
      .page:hover {
        background: #3a3a3a;
        color: #eee;
      }
      .page.active {
        background: #4a6fa5;
        border-color: #6b93c4;
        color: #fff;
        cursor: default;
      }
    </style>
    <div className="panel">
      <div className="pages">
        <a className="page active" href="/">sigma</a>
        <a className="page" href="/spike.html">deckgl</a>
      </div>
      <div className="presets">
        @for (const p of presets; key p.id) {
          <button
            className={p.id === activePreset ? 'preset active' : 'preset'}
            onClick={() => onPreset(p.id)}
          >
            {p.label}
          </button>
        }
      </div>
      <div className="view-row">
        <span>color</span>
        <select
          id="color-mode"
          name="color-mode"
          aria-label="color by metric"
          value={colorMode}
          onChange={(e) => onColorMode(e.target.value)}
        >
          @for (const m of colorModes; key m.id) {
            <option value={m.id}>{m.label}</option>
          }
        </select>
      </div>
      <div className="view-row">
        <span>snap</span>
        <select
          id="snapshot-picker"
          name="snapshot-picker"
          aria-label="snapshot"
          value={activeSnapshot ?? ''}
          onChange={(e) => onSnapshot(e.target.value)}
        >
          @for (const s of snapshots; key s.id) {
            <option value={s.id}>{s.label}</option>
          }
        </select>
      </div>
      <h4>NODES</h4>
      @for (const g of nodeGroups; key g) {
        <label className="frow">
          <input
            type="checkbox"
            checked={!hiddenNodes.has(g)}
            onChange={() => onToggleNode(g)}
          />
          <span className="grow">{g}</span>
          <span
            className="swatch"
            style={{ background: nodeColors[g] ?? '#999' }}
          />
        </label>
      }
      <h4>EDGES</h4>
      @for (const t of edgeTypes; key t) {
        <label className="frow">
          <input
            type="checkbox"
            checked={!hiddenEdges.has(t)}
            onChange={() => onToggleEdge(t)}
          />
          <span className="grow">{t}</span>
          <span
            className="swatch"
            style={{ background: edgeColors[t] ?? '#999' }}
          />
        </label>
      }
      <div className="buttons">
        <button onClick={onAll}>all</button>
        <button onClick={onNone}>none</button>
      </div>
    </div>
  </>
}
