from datetime import date
from sap_fica_mcp.domain.errors import UnsupportedOperation
from sap_fica_mcp.security.authorization import Grant


class MetadataRequired:
    """Explicit disabled capability; no guessed payment/document URLs."""

    async def document(self, number: str, grant: Grant) -> None:
        raise UnsupportedOperation()

    async def payments(self, grant: Grant, start: date, end: date, limit: int) -> None:
        raise UnsupportedOperation()
