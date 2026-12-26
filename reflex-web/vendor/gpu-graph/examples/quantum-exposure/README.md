# Quantum exposure: npm and PyPI on a gpu-graph

Which open-source packages are exposed to quantum-breakable cryptography? This
example builds the npm and PyPI dependency graph from
[deps.dev](https://deps.dev), colors every package by how many dependency hops
separate it from a library that implements RSA or elliptic-curve
cryptography, lays it out once and draws it with gpu-graph.

Explore the live map at [quantum.lodgelabs.ai](https://quantum.lodgelabs.ai).

It measures **exposure, not vulnerability**: a path to one of these libraries,
not proof that a package calls its RSA or elliptic-curve code.

Built by [Lodge](https://lodgelabs.ai?utm_source=github&utm_medium=example&utm_campaign=quantum-graph).
The viewer in `app/` searches any npm or PyPI package and draws its path to
the crypto library it depends on.

## The snapshot of 2026-11-30

| | npm | PyPI |
| --- | --- | --- |
| Packages | 4,247,861 | 918,880 |
| Exposed | 222,899 | 74,748 |
| Drawn | 798,226 | 117,304 |

The drawn graph has 915,530 packages and 3,137,208 dependency edges: every
package that at least one other package depends on, plus the exposure path of
each. Its layout took 299 seconds in one Node process on an Apple M5. The
`.ggraph` file is 71 MB.

The counts leave out 9,242,319 npm rows that are not packages (bundled-
dependency paths and malware placeholders), 1,527 npm spam hubs and the
256,150 packages that depend on them. `pipeline/spam.py` says how a hub is
found.

## Download the data

The packages, dependencies, drawn graph, seeds and the list of packages left
out as spam are in the
[quantum-exposure-2026-11-30 release](https://github.com/lodge-data/gpu-graph/releases/tag/quantum-exposure-2026-11-30),
under CC-BY 4.0. Its README describes every file and column.

## Rebuild it

Needs [uv](https://docs.astral.sh/uv/), Node 22.6 or newer, `npm ci` in the
repository root, and a Google Cloud project with BigQuery enabled and
application default credentials (`gcloud auth application-default login`).

```bash
GCP_PROJECT=my-project ./pipeline/run.sh
```

| Step | |
| --- | --- |
| `pipeline/extract.py` | Runs `pipeline/sql/*.sql` against `bigquery-public-data.deps_dev_v1` in a scratch dataset of your project (tables expire in 7 days) and downloads nodes and edges as Parquet. About 38 GB scanned, inside BigQuery's free monthly query allowance. |
| `pipeline/spam.py` | Finds the npm spam hubs: packages that thousands of throwaway packages depend on but almost nobody downloads, judged with the public npm downloads API. Writes `spam_hubs.json` with the evidence for each. |
| `pipeline/build.py` | Leaves out the spam hubs, their dependents and the rows that are not packages, then breadth-first exposure distances from the seeds in `pipeline/seeds.json`, the drawn subset, and the CSV dataset. |
| `pipeline/layout.ts` | gpu-graph's multilevel layout, ranks (seeds first, then most depended on), colors by exposure, writes `quantum-exposure.ggraph`. |
| `pipeline/bundle.py` | The downloadable dataset: README with the real counts, license, checksums. |
| `pipeline/tiles.ts` | The viewer's tile pyramid (`site/data/tiles/`): about 1,200 gzipped tiles of at most 2,048 nodes, read by gpu-graph's tiled window source, so a phone loads under 1 MB to draw the map. |
| `pipeline/app_data.py` | The viewer's search index over all 14.7M packages (range shards of about 128 KB) and per-package details with exposure paths. |

Output lands in `data/` (about 3 GB, git-ignored).

## The viewer

`app/` is a static site: Vite builds the page into the site directory next
to `data/`, and a Cloudflare Worker (`app/worker/`) gives each package page,
like `/npm/ethers`, its own title and link preview.

```bash
npx vite --config examples/quantum-exposure/app/vite.config.ts   # http://127.0.0.1:21180
QUANTUM_SITE_DIR=<data>/site npx vite build --config examples/quantum-exposure/app/vite.config.ts
cd examples/quantum-exposure/app && npx wrangler deploy --config wrangler.jsonc --assets <data>/site
```

`app/scripts/og-image.ts` renders the link-preview image from the running
page. `exapp/build.ts` assembles the same viewer as a Lodge app with a smaller
graph compiled in (the 30,000 most depended-on packages and their paths),
because a Lodge app cannot fetch.

## Data license

deps.dev data is CC-BY 4.0, (c) Google LLC. The derived dataset is CC-BY 4.0
from Lodge Labs. See [DATA_LICENSE.md](DATA_LICENSE.md). The code is MIT.
