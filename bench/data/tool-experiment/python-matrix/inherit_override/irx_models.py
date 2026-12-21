class IrxBase:
    def irx_run(self) -> str:
        return "base"

class IrxChild(IrxBase):
    # pyrefly: ignore[bad-override, missing-override-decorator]
    def irx_run(self) -> str:
        return "child"
