"""Legacy stage descriptor and dialect/capability checks."""

from __future__ import annotations

from dataclasses import dataclass

from ..cypher.dialect import CYPHER25
from ..cypher.driver import CypherDriver
from ..cypher.errors import CapabilityMismatchError, DialectMismatchError


@dataclass(frozen=True, slots=True)
class LegacyStageDescriptor:
    """Requirements a legacy Cypher stage places on the selected driver."""

    name: str
    dialect: str = CYPHER25
    required_capabilities: frozenset[str] = frozenset()

    def validate(self, driver: CypherDriver) -> None:
        """Reject an incompatible driver before the stage starts.

        Raises:
            DialectMismatchError: If the driver speaks another dialect.
            CapabilityMismatchError: If the driver lacks a required capability.
        """
        if driver.dialect != self.dialect:
            raise DialectMismatchError(
                f"{self.name}: requires dialect {self.dialect!r}, "
                f"driver provides {driver.dialect!r}"
            )
        capabilities = driver.capabilities
        missing = capabilities.missing(self.required_capabilities)
        if missing:
            raise CapabilityMismatchError(
                f"{self.name}: driver lacks required capabilities "
                f"{sorted(missing)}"
            )
