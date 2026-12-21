# pyrefly: ignore[missing-import]
from srx_pkg import *
# pyrefly: ignore[missing-import]
from srx_ns.part import srx_leaf

# pyrefly: ignore[implicit-any-parameter]
def srx_entry(value):
    # pyrefly: ignore[unknown-name]
    return srx_run(value) + srx_leaf(value)
