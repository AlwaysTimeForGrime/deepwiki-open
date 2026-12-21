from __future__ import annotations
from typing import TYPE_CHECKING
# pyrefly: ignore[missing-import]
import drx_target

if TYPE_CHECKING:
    # pyrefly: ignore[missing-import]
    from drx_types import DrxProtocol

# pyrefly: ignore[implicit-any-parameter]
def drx_helper(value):
    return value

def drx_entry(value: DrxProtocol):
    checked = drx_helper(value)
    return getattr(drx_target, "drx_service")(checked)
