# pyrefly: ignore[implicit-any-parameter]
def nrx_identity(function):
    return function

@nrx_identity
# pyrefly: ignore[implicit-any-parameter]
def nrx_decorated(value):
    return value

class NrxRecord:
    @property
    def nrx_value(self) -> int:
        return 7

def nrx_read(record: NrxRecord) -> int:
    return record.nrx_value

# pyrefly: ignore[implicit-any-parameter]
def nrx_outer(value):
    # pyrefly: ignore[implicit-any-parameter]
    def nrx_helper(item):
        return item + 1
    # pyrefly: ignore[implicit-any-parameter]
    def nrx_inner(item):
        return nrx_helper(item)
    return nrx_inner(value)
