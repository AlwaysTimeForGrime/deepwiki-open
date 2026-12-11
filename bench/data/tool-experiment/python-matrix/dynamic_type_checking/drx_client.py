from __future__ import annotations
from typing import TYPE_CHECKING
import drx_target

if TYPE_CHECKING:
    from drx_types import DrxProtocol

def drx_helper(value):
    return value

def drx_entry(value: DrxProtocol):
    checked = drx_helper(value)
    return getattr(drx_target, "drx_service")(checked)
