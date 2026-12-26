#!/usr/bin/env bash
# Rebuild the quantum-exposure graph end to end.
#
#   GCP_PROJECT=my-project ./run.sh [data dir]
#
# The data dir (default ../data) ends up holding about 3 GB: raw Parquet from
# deps.dev, the layout inputs, the .ggraph, the downloadable dataset, and
# site/: the viewer's tiles, search index and package details.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
data="${1:-$here/../data}"
: "${GCP_PROJECT:?set GCP_PROJECT to the Google Cloud project that runs the BigQuery queries}"

cd "$here"
uv run -q extract.py --project "$GCP_PROJECT" --out "$data/raw"
uv run -q spam.py --raw "$data/raw"
uv run -q build.py --raw "$data/raw" --out "$data/build"
node --experimental-strip-types --no-warnings --max-old-space-size=10000 layout.ts "$data/build"
uv run -q bundle.py --build "$data/build"
node --experimental-strip-types --no-warnings tiles.ts "$data/build" "$data/site"
uv run -q app_data.py --raw "$data/raw" --build "$data/build" --out "$data/site"
