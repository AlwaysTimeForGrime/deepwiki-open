# pyrefly: ignore[missing-import]
from irx_models import IrxBase, IrxChild

def irx_entry(base: IrxBase, child: IrxChild):
    return base.irx_run(), child.irx_run()
