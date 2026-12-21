# pyrefly: ignore[missing-import]
from .worker import srx_target

# pyrefly: ignore[implicit-any-parameter]
def srx_run(value):
    return srx_target(value)
