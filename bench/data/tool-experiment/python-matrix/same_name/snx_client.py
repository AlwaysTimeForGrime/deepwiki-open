# pyrefly: ignore[missing-import]
from snx_left import snx_process as left_process
# pyrefly: ignore[missing-import]
from snx_right import snx_process as right_process
# pyrefly: ignore[missing-import]
from snx_models import SnxAlpha, SnxBeta

# pyrefly: ignore[implicit-any-parameter]
def snx_entry(value, left: SnxAlpha, right: SnxBeta):
    return left_process(value), right_process(value), left.snx_run(), right.snx_run()
