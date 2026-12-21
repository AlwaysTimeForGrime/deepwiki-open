"""Compatibility entry point; the CLI implementation lives in cerberus_bench_cli."""

# pyrefly: ignore[missing-import]
from cerberus_bench_cli.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
