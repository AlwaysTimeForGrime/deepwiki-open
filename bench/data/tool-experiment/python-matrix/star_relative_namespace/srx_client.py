from srx_pkg import *
from srx_ns.part import srx_leaf

def srx_entry(value):
    return srx_run(value) + srx_leaf(value)
