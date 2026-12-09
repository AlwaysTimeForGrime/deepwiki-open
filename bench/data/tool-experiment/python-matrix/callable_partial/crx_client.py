from functools import partial
from crx_ops import CrxCallable, crx_scale

def crx_entry(value):
    callable_obj = CrxCallable()
    partial_fn = partial(crx_scale, 2)
    return callable_obj(value), partial_fn(value)
