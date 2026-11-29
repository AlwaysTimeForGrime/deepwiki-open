"""Compatibility entry point; the CLI implementation lives in deepwiki_bench_cli."""

from deepwiki_bench_cli.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
