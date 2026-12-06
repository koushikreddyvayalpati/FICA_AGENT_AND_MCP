import json
from pathlib import Path
import httpx
import pytest
from sap_fica_mcp.sap.balance_adapter import BalanceFunctionAdapter
from sap_fica_mcp.sap.balance_binding import BalanceBinding
from sap_fica_mcp.sap.http_client import SAPClient
from sap_fica_mcp.sap.odata import ODataV4
from sap_fica_mcp.domain.balances import calculate
from sap_fica_mcp.domain.errors import UnsupportedOperation
from sap_fica_mcp.settings import Settings
from tests.helpers import asynchronous, GRANT
from tests.unit.test_balances import REQUEST


@asynchronous
async def test_metadata_compiled_function_get():
    xml = Path("tests/fixtures/contract.synthetic.xml").read_bytes()

    def respond(request):
        assert request.method == "GET"
        assert "SAP__self.RetrieveAccountBalance(" in request.url.path
        assert "BusinessPartner='1000586'" in request.url.path
        assert "CompanyCode='1000'" in request.url.path
        assert request.url.params["sap-client"] == "100"
        assert "$select" not in request.url.params
        return httpx.Response(200, json=json.loads(Path("tests/fixtures/balance.json").read_text()))

    client = SAPClient(Settings(), httpx.MockTransport(respond))
    try:
        adapter = BalanceFunctionAdapter(ODataV4(client), xml)
        result = calculate(REQUEST, await adapter.balance_items(REQUEST, GRANT), adapter.source)
        assert str(result.balances[0].amount) == "226.00"
    finally:
        await client.close()


@pytest.mark.parametrize(
    "old,new",
    [
        (b"Edm.Date", b"Edm.DateTimeOffset"),
        (b'IsBound="true"', b'IsBound="false"'),
        (b'Name="CompanyCode"', b'Name="UnknownSelection"'),
        (b'Alias="SAP__self"', b'Alias="Other"'),
    ],
)
def test_unrecognized_signature_never_guessed(old, new):
    xml = Path("tests/fixtures/contract.synthetic.xml").read_bytes().replace(old, new)
    with pytest.raises(UnsupportedOperation):
        BalanceBinding(xml)
