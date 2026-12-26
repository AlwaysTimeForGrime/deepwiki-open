"""Forward the retired web spike entry point to the packaged Reflex service."""

from cerberus_bench.reflex.service import main

if __name__ == "__main__":
    raise SystemExit(main())
