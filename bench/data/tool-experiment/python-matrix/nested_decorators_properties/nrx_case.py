def nrx_identity(function):
    return function

@nrx_identity
def nrx_decorated(value):
    return value

class NrxRecord:
    @property
    def nrx_value(self):
        return 7

def nrx_read(record: NrxRecord):
    return record.nrx_value

def nrx_outer(value):
    def nrx_helper(item):
        return item + 1
    def nrx_inner(item):
        return nrx_helper(item)
    return nrx_inner(value)
