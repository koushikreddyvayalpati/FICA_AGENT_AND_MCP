import json
from pathlib import Path
import pytest
from sap_fica_mcp.sap.normalization import balance_item
from sap_fica_mcp.domain.errors import SAPDataValidationError


def test_required_fields_fail_closed():
    row = json.loads(Path("tests/fixtures/balance.json").read_text())["value"][0]
    for field in row:
        missing = {k: v for k, v in row.items() if k != field}
        with pytest.raises(SAPDataValidationError):
            balance_item(missing, company_code="1000")
