# Data license and attribution

The package and dependency data in this example comes from
[deps.dev](https://deps.dev), the Open Source Insights project by Google,
through its public BigQuery dataset `bigquery-public-data.deps_dev_v1`.

deps.dev data is licensed under the
[Creative Commons Attribution 4.0 International License (CC-BY 4.0)](https://creativecommons.org/licenses/by/4.0/).
Attribution: Open Source Insights (deps.dev), (c) Google LLC.

The derived dataset published with this example (exposure distances, exposure
paths, the drawn subset, the layout and the `.ggraph` file) is released under
the same license, CC-BY 4.0, by Lodge Labs, Inc. When you reuse it, credit
both: "Data: Open Source Insights (deps.dev), Google LLC, CC-BY 4.0. Exposure
analysis: Lodge Labs, CC-BY 4.0."

Changes made to the source data: package versions reduced to each package's
newest release, declared runtime dependencies reduced to package-level edges,
PyPI names normalized per PEP 503, and exposure distances computed from a
curated list of public-key cryptography packages (`pipeline/seeds.json`).

The code in this example is MIT licensed, like the rest of gpu-graph.
