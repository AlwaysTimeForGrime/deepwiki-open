# pyrefly: ignore[implicit-any-parameter]
def crx_scale(factor, value):
    return factor * value

class CrxCallable:
    # pyrefly: ignore[implicit-any-parameter]
    def __call__(self, value):
        return value + 3
