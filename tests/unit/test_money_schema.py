from decimal import Decimal

import pytest
from jsonschema import validate
from pydantic import ValidationError

from sap_fica_mcp.domain.models import CurrencyBalance


@pytest.mark.parametrize("amount", ["226.00", "-0.00000001", "0", "1E+15"])
def test_portable_money_schema_matches_decimal_wire_output(amount):
    value = CurrencyBalance(currency="USD", amount=Decimal(amount))
    schema = CurrencyBalance.model_json_schema()
    pattern = schema["properties"]["amount"]["pattern"]
    assert "(?" not in pattern
    output = value.model_dump(mode="json")
    validate(output, schema)
    assert Decimal(output["amount"]) == Decimal(amount)


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "0.000000001", "10000000000000000"])
def test_wire_schema_does_not_relax_runtime_precision(amount):
    with pytest.raises(ValidationError):
        CurrencyBalance(currency="USD", amount=amount)
