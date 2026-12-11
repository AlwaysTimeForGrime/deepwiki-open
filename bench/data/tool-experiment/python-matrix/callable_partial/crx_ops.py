def crx_scale(factor, value):
    return factor * value

class CrxCallable:
    def __call__(self, value):
        return value + 3
