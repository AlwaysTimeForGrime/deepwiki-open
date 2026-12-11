class IrxBase:
    def irx_run(self):
        return "base"

class IrxChild(IrxBase):
    def irx_run(self):
        return "child"
