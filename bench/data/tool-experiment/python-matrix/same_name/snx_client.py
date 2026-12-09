from snx_left import snx_process as left_process
from snx_right import snx_process as right_process
from snx_models import SnxAlpha, SnxBeta

def snx_entry(value, left: SnxAlpha, right: SnxBeta):
    return left_process(value), right_process(value), left.snx_run(), right.snx_run()
