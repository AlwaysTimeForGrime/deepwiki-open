import pytest

@pytest.mark.xfail(reason="known", strict=False)
def test_delta():
    assert True
