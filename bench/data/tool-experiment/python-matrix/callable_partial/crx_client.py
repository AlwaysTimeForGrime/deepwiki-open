from functools import partial
# pyrefly: ignore[missing-import]
from crx_ops import CrxCallable, crx_scale

# pyrefly: ignore[implicit-any-parameter]
def crx_entry(value):
    callable_obj = CrxCallable()
    partial_fn = partial(crx_scale, 2)
    return callable_obj(value), partial_fn(value)
