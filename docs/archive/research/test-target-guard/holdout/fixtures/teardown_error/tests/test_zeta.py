import pytest

@pytest.fixture
def resource():
    yield
    raise RuntimeError("teardown broken")

def test_zeta(resource):
    assert True
