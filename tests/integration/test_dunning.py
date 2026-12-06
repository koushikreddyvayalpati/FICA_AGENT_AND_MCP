from datetime import date
from pathlib import Path
import httpx
import pytest
from sap_fica_mcp.sap.dunning import Dunning
from sap_fica_mcp.sap.http_client import SAPClient
from sap_fica_mcp.sap.odata import ODataV4
from sap_fica_mcp.sap.metadata import inspect_metadata
from sap_fica_mcp.domain.errors import SAPDataValidationError, AccountAccessDenied
from sap_fica_mcp.settings import Settings
from tests.helpers import asynchronous, GRANT


def test_metadata_is_synthetic_and_declared_navigation_only():
    metadata = inspect_metadata(Path("tests/fixtures/dunning.synthetic.xml").read_bytes())
    assert metadata.navigation["Notice"] == ("_DunItem",)
    assert set(metadata.entities) == {"CADunning", "CADunningItem"}


@pytest.mark.parametrize(
    "xml", [b'<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><x/>', b"<x>", b"\x00"]
)
def test_unsafe_metadata(xml):
    with pytest.raises(SAPDataValidationError):
        inspect_metadata(xml)


@pytest.mark.parametrize("foreign", [False, True])
@asynchronous
async def test_dunning_adapter(foreign):
    row = dict(
        ContractAccount="999" if foreign else "20000140",
        BusinessPartner="1000586",
        CADocumentNumber="1000006",
        CANetDueDate="2026-01-01",
        CADunningAmount="10.00",
        CADunningLevel="1",
        TransactionCurrency="USD",
        CAMassRunDate="2026-01-31",
        CADunningNoticeIsReversed=False,
    )
    client = SAPClient(
        Settings(), httpx.MockTransport(lambda r: httpx.Response(200, json={"value": [row]}))
    )
    try:
        adapter = Dunning(ODataV4(client))
        if foreign:
            with pytest.raises(AccountAccessDenied):
                await adapter.items(GRANT, 10)
        else:
            assert (await adapter.items(GRANT, 10))[0].document == "1000006"
            assert len(await adapter.history(GRANT, date(2026, 1, 1), date(2026, 2, 1), 10)) == 1
        with pytest.raises(SAPDataValidationError):
            await adapter.history(GRANT, date(2020, 1, 1), date(2026, 1, 1), 10)
    finally:
        await client.close()
