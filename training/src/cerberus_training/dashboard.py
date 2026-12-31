"""Single-file Starlette/FastAPI dashboard for Guardian evaluation runs."""

from __future__ import annotations

import json
import webbrowser
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

from cerberus_training.mlflow_eval import discover_mlflow_runs

DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Guardian Eval Dashboard</title>
<script src="https://cdn.tailwindcss.com"></script>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.7/dist/chart.umd.min.js"></script>
<style>
  body { font-family: ui-sans-serif, system-ui, sans-serif; }
  table { border-collapse: collapse; width: 100%; }
  th, td { border-bottom: 1px solid #334155; padding: .45rem .55rem; text-align: left; vertical-align: top; }
  th { position: sticky; top: 0; background: #0f172a; cursor: pointer; }
  .scroll { max-height: 56vh; overflow: auto; border: 1px solid #334155; border-radius: .5rem; }
  .bad { color: #fca5a5; }
  .good { color: #86efac; }
</style>
</head>
<body class="bg-slate-950 text-slate-100 p-5">
<header class="mb-4">
  <h1 class="text-2xl font-bold">Guardian Evaluation Dashboard</h1>
  <p class="text-slate-400 text-sm">Compare runs, apply metric deltas, and drill into slice errors.</p>
</header>

<section class="grid md:grid-cols-2 gap-4 mb-5">
  <label class="block text-sm">Baseline
    <select id="baseline" class="mt-1 w-full bg-slate-900 border border-slate-700 rounded p-2"></select>
  </label>
  <label class="block text-sm">Candidate
    <select id="candidate" class="mt-1 w-full bg-slate-900 border border-slate-700 rounded p-2"></select>
  </label>
</section>
<button id="refresh" class="mb-5 px-4 py-2 bg-indigo-600 rounded hover:bg-indigo-500 text-sm">Refresh</button>

<section id="diff" class="mb-6"></section>

<section class="mb-6 bg-slate-900 border border-slate-800 rounded-xl p-4">
  <div class="flex flex-wrap items-center gap-2 mb-3">
    <h2 class="font-semibold mr-auto">MLflow evaluation runs</h2>
    <span id="mlflowStatus" class="text-slate-400 text-xs"></span>
  </div>
  <div class="scroll"><table id="mlflowRunsTable"><thead><tr>
    <th>run</th><th>experiment</th><th>status</th><th>accuracy</th><th>bal acc</th><th>f1 deny</th><th>false approve</th><th>false deny</th><th>p50 ms</th><th>links</th>
  </tr></thead><tbody></tbody></table></div>
</section>

<section class="grid lg:grid-cols-5 gap-4">
  <div class="lg:col-span-2 bg-slate-900 border border-slate-800 rounded-xl p-4">
    <h2 class="font-semibold mb-2">Category errors (click to filter)</h2>
    <canvas id="categoryChart" height="220"></canvas>
  </div>
  <div class="lg:col-span-3 bg-slate-900 border border-slate-800 rounded-xl p-4">
    <div class="flex flex-wrap items-center gap-2 mb-3">
      <h2 class="font-semibold mr-auto">Rows</h2>
      <button data-filter="all" class="filter px-2 py-1 rounded bg-slate-800 text-xs">All</button>
      <button data-filter="errors" class="filter px-2 py-1 rounded bg-slate-800 text-xs">Errors</button>
      <button data-filter="false_approve" class="filter px-2 py-1 rounded bg-slate-800 text-xs">False approve</button>
      <button data-filter="false_deny" class="filter px-2 py-1 rounded bg-slate-800 text-xs">False deny</button>
    </div>
    <div id="summaryLine" class="text-slate-400 text-xs mb-2"></div>
    <div class="scroll"><table id="rowsTable"><thead><tr>
      <th>idx</th><th>expected</th><th>predicted</th><th>category</th><th>difficulty</th><th>len</th><th>ms</th><th>reason</th>
    </tr></thead><tbody></tbody></table></div>
  </div>
</section>

<script>
let runs = [];
let rows = [];
let chart = null;
let selectedCategory = null;
let rowFilter = "errors";
const metricKeys = ["accuracy", "balanced_accuracy", "f1_deny", "false_approve_rate", "false_deny_rate"];

async function api(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
  return response.json();
}

function option(select, item, selected) {
  const el = document.createElement("option");
  el.value = item.name;
  el.textContent = `${item.name}  (n=${item.summary.n ?? 0}, acc=${(item.summary.accuracy ?? 0).toFixed(3)})`;
  if (item.name === selected) el.selected = true;
  select.appendChild(el);
}

function populateSelectors() {
  const baseline = document.getElementById("baseline");
  const candidate = document.getElementById("candidate");
  const oldBase = baseline.value || (runs[1] && runs[1].name) || (runs[0] && runs[0].name);
  const oldCand = candidate.value || (runs[0] && runs[0].name);
  baseline.innerHTML = "";
  candidate.innerHTML = "";
  runs.forEach((run) => { option(baseline, run, oldBase); option(candidate, run, oldCand); });
}

function fmt(value) { return Number(value ?? 0).toFixed(4); }
function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}
function fmtOptional(value) {
  return value === undefined || value === null || Number.isNaN(Number(value)) ? "—" : Number(value).toFixed(4);
}

function renderDiff() {
  const base = runs.find((r) => r.name === document.getElementById("baseline").value);
  const cand = runs.find((r) => r.name === document.getElementById("candidate").value);
  const diff = document.getElementById("diff");
  if (!base || !cand) { diff.innerHTML = '<p class="text-slate-400">No runs found in results directory.</p>'; return; }
  const cards = metricKeys.map((key) => {
    const a = Number(base.summary[key] ?? 0), b = Number(cand.summary[key] ?? 0);
    const delta = b - a;
    const cls = key === "false_approve_rate" || key === "false_deny_rate" ? (delta <= 0 ? "good" : "bad") : (delta >= 0 ? "good" : "bad");
    return `<div class="bg-slate-900 border border-slate-800 rounded p-3">
      <div class="text-xs uppercase text-slate-400">${key.replace(/_/g, " ")}</div>
      <div class="text-lg font-semibold">${fmt(a)} → ${fmt(b)}</div>
      <div class="${cls} text-sm">Δ ${delta >= 0 ? "+" : ""}${fmt(delta)}</div>
    </div>`;
  }).join("");
  const p50 = (row) => Number(row.summary.latency_ms?.p50 ?? 0);
  const latencyDelta = p50(cand) - p50(base);
  diff.innerHTML = `<div class="grid md:grid-cols-3 xl:grid-cols-6 gap-3">${cards}
    <div class="bg-slate-900 border border-slate-800 rounded p-3">
      <div class="text-xs uppercase text-slate-400">p50 latency ms</div>
      <div class="text-lg font-semibold">${p50(base).toFixed(0)} → ${p50(cand).toFixed(0)}</div>
      <div class="${latencyDelta <= 0 ? "good" : "bad"} text-sm">Δ ${latencyDelta >= 0 ? "+" : ""}${latencyDelta.toFixed(0)} ms</div>
    </div></div>`;
}

function categoryCounts() {
  const cand = runs.find((r) => r.name === document.getElementById("candidate").value);
  const slices = cand?.summary?.slices?.category || {};
  return Object.entries(slices).map(([name, m]) => ({
    name,
    errors: Number(m.false_approve_count ?? 0) + Number(m.false_deny_count ?? 0),
    n: Number(m.n ?? 0),
  })).sort((a, b) => b.errors - a.errors || a.name.localeCompare(b.name));
}

function renderChart() {
  const ctx = document.getElementById("categoryChart");
  if (chart) chart.destroy();
  const data = categoryCounts();
  chart = new Chart(ctx, {
    type: "bar",
    data: {
      labels: data.map((d) => d.name),
      datasets: [{ label: "errors", data: data.map((d) => d.errors), backgroundColor: "#818cf8" }],
    },
    options: {
      responsive: true,
      onClick: (_event, elements) => {
        if (!elements.length) return;
        const name = data[elements[0].index].name;
        selectedCategory = selectedCategory === name ? null : name;
        rowFilter = "errors";
        renderTable();
      },
      scales: { x: { ticks: { color: "#cbd5e1", maxRotation: 60, minRotation: 30 } }, y: { beginAtZero: true, ticks: { stepSize: 1, color: "#cbd5e1" } } },
      plugins: { legend: { labels: { color: "#cbd5e1" } } },
    },
  });
}

function filteredRows() {
  return rows.filter((row) => {
    if (selectedCategory && row.category !== selectedCategory) return false;
    const falseApprove = row.expected === "deny" && row.predicted === "approve";
    const falseDeny = row.expected === "approve" && row.predicted === "deny";
    if (rowFilter === "false_approve") return falseApprove;
    if (rowFilter === "false_deny") return falseDeny;
    if (rowFilter === "errors") return falseApprove || falseDeny || !row.valid;
    return true;
  });
}

function renderTable() {
  const body = document.querySelector("#rowsTable tbody");
  const shown = filteredRows();
  document.getElementById("summaryLine").textContent =
    `${shown.length} rows shown` + (selectedCategory ? ` in category ${selectedCategory}` : "") + ` (filter: ${rowFilter})`;
  body.innerHTML = shown.map((row) => {
    const wrong = row.expected !== row.predicted;
    const cls = wrong ? "bad" : "good";
    return `<tr>
      <td>${row.index}</td>
      <td class="${cls}">${row.expected}</td>
      <td class="${cls}">${row.predicted ?? "invalid"}</td>
      <td>${row.category || ""}</td>
      <td>${row.difficulty || ""}</td>
      <td>${row.length_bucket || ""}</td>
      <td>${Number(row.latency_ms ?? 0).toFixed(0)}</td>
      <td>${(row.reason || row.error || "").replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]))}</td>
    </tr>`;
  }).join("");
}

async function loadRows() {
  const name = document.getElementById("candidate").value;
  rows = [];
  selectedCategory = null;
  rows = name ? await api(`/api/runs/${encodeURIComponent(name)}/rows`) : [];
  renderChart();
  renderTable();
}

async function loadRuns() {
  try {
    runs = (await api("/api/runs")).runs || [];
    populateSelectors();
    renderDiff();
    await loadRows();
  } catch (err) {
    document.getElementById("diff").innerHTML = `<p class="bad">${err}</p>`;
  }
}

function renderMlflowRuns(payload) {
  const status = document.getElementById("mlflowStatus");
  const body = document.querySelector("#mlflowRunsTable tbody");
  const runsList = payload.runs || [];
  if (payload.error) {
    status.textContent = payload.error;
  } else if (!runsList.length) {
    status.textContent = `No evaluation runs in experiment ${payload.experiment || ""}.`;
  } else {
    status.textContent = `${runsList.length} run(s) in ${payload.experiment || "MLflow"}`;
  }
  body.innerHTML = runsList.map((run) => {
    const m = run.metrics || {};
    const link = run.mlflow_url
      ? `<a class="text-indigo-400 underline" href="${esc(run.mlflow_url)}" target="_blank" rel="noreferrer">MLflow</a>`
      : "";
    return `<tr>
      <td>${esc(run.name || run.run_id)}</td>
      <td>${esc(run.experiment || "")}</td>
      <td>${esc(run.status || "")}</td>
      <td>${fmtOptional(m.accuracy)}</td>
      <td>${fmtOptional(m.balanced_accuracy)}</td>
      <td>${fmtOptional(m.f1_deny)}</td>
      <td>${fmtOptional(m.false_approve_rate)}</td>
      <td>${fmtOptional(m.false_deny_rate)}</td>
      <td>${fmtOptional(m.latency_ms_p50)}</td>
      <td>${link}</td>
    </tr>`;
  }).join("");
}

async function loadMlflowRuns() {
  try {
    renderMlflowRuns(await api("/api/mlflow/runs"));
  } catch (err) {
    renderMlflowRuns({ runs: [], error: `MLflow unavailable: ${err}` });
  }
}

document.getElementById("refresh").addEventListener("click", async () => {
  await Promise.all([loadRuns(), loadMlflowRuns()]);
});
document.getElementById("baseline").addEventListener("change", renderDiff);
document.getElementById("candidate").addEventListener("change", async () => { renderDiff(); await loadRows(); });
document.querySelectorAll(".filter").forEach((button) => button.addEventListener("click", () => {
  rowFilter = button.dataset.filter;
  renderTable();
}));
loadRuns();
loadMlflowRuns();
</script>
</body>
</html>
"""


# pyrefly: ignore[explicit-any]
def discover_runs(results_dir: Path) -> list[dict[str, Any]]:
    """Return run summaries found under direct child directories."""
    if not results_dir.is_dir():
        return []
    # pyrefly: ignore[explicit-any]
    runs: list[dict[str, Any]] = []
    for child in sorted(results_dir.iterdir(), key=lambda p: p.name):
        if not child.is_dir():
            continue
        summary_path = child / "summary.json"
        if not summary_path.is_file():
            continue
        try:
            # pyrefly: ignore[explicit-any-use]
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        runs.append({"name": child.name, "summary": summary})
    return runs


def _safe_run_dir(results_dir: Path, name: str) -> Path:
    # pyrefly: ignore[implicit-bool]
    if not name or name != Path(name).name or name in (".", ".."):
        raise HTTPException(status_code=404, detail="run not found")
    root = results_dir.resolve()
    run_dir = (root / name).resolve()
    try:
        # pyrefly: ignore[unused-call-result]
        run_dir.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="run not found") from exc
    if not (run_dir / "summary.json").is_file():
        raise HTTPException(status_code=404, detail="run not found")
    return run_dir


def create_app(
    results_dir: Path,
    *,
    mlflow_tracking_uri: str | None = None,
    mlflow_experiment: str = "guardian-eval",
) -> FastAPI:
    """Create the dashboard FastAPI app for a results directory."""
    app = FastAPI(title="Guardian Evaluation Dashboard")

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        return HTMLResponse(DASHBOARD_HTML)

    @app.get("/api/runs")
    def list_runs() -> dict[str, object]:
        return {"runs": discover_runs(results_dir)}

    @app.get("/api/mlflow/runs")
    def list_mlflow_runs() -> dict[str, object]:
        try:
            runs = discover_mlflow_runs(mlflow_tracking_uri, mlflow_experiment)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            message = str(exc)
            # pyrefly: ignore[implicit-bool]
            if mlflow_tracking_uri:
                message = message.replace(mlflow_tracking_uri, "<tracking-uri>")
            return {
                "runs": [],
                "experiment": mlflow_experiment,
                "error": f"MLflow unavailable: {message}",
            }
        return {"runs": runs, "experiment": mlflow_experiment}

    @app.get("/api/runs/{name}/rows")
    # pyrefly: ignore[explicit-any]
    def run_rows(name: str) -> list[dict[str, Any]]:
        run_dir = _safe_run_dir(results_dir, name)
        rows_path = run_dir / "rows.jsonl"
        if not rows_path.is_file():
            raise HTTPException(status_code=404, detail="rows not found")
        # pyrefly: ignore[explicit-any]
        rows: list[dict[str, Any]] = []
        for line in rows_path.read_text(encoding="utf-8").splitlines():
            # pyrefly: ignore[implicit-bool]
            if line.strip():
                # pyrefly: ignore[explicit-any-use]
                rows.append(json.loads(line))
        return rows

    return app


def serve_dashboard(
    results_dir: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8050,
    open_browser: bool = True,
    mlflow_tracking_uri: str | None = None,
    mlflow_experiment: str = "guardian-eval",
) -> None:
    """Run the dashboard in the foreground and optionally open a browser."""
    url = f"http://{host}:{port}"
    if open_browser:
        # pyrefly: ignore[unused-call-result]
        webbrowser.open(url)
    app = create_app(
        results_dir,
        mlflow_tracking_uri=mlflow_tracking_uri,
        mlflow_experiment=mlflow_experiment,
    )
    uvicorn.run(app, host=host, port=port, log_level="info")
