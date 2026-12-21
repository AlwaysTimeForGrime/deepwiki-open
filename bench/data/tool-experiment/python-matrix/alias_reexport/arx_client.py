# pyrefly: ignore[missing-import]
from arx_pkg import arx_transform as chosen_transform

# pyrefly: ignore[implicit-any-parameter]
def arx_entry(value):
    saved = chosen_transform
    return chosen_transform(value)
