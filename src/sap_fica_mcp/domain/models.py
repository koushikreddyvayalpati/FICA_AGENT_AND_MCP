from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    SerializerFunctionWrapHandler,
    WithJsonSchema,
    model_serializer,
)

Identifier = Annotated[str, Field(pattern=r"^[0-9]{1,20}$")]
Limit = Annotated[int, Field(ge=1, le=100)]
# Portable wire schema: runtime Decimal validation retains the precision limits.
Money = Annotated[
    Decimal,
    Field(allow_inf_nan=False, max_digits=24, decimal_places=8),
    PlainSerializer(lambda value: format(value, "f"), return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "pattern": r"^[+-]?[0-9]+(\.[0-9]+)?$"}),
]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class BalanceRequest(Model):
    contract_account: Identifier
    business_partner: Identifier | None = None
    key_date: date | None = None
    include_statistical: bool = False


class Item(Model):
    contract_account: Identifier
    business_partner: Identifier
    company_code: Annotated[str, Field(pattern=r"^[A-Z0-9]{4}$")]
    document: Identifier
    bp_item: Identifier
    sub_item: Identifier
    repetition_item: Identifier
    open_amount: Money
    due_amount: Money
    currency: Currency
    due_date: date
    statistical: bool
    clearing_status: Literal["", "9"]

    def identity(self) -> tuple[str, ...]:
        return (
            self.contract_account,
            self.business_partner,
            self.document,
            self.bp_item,
            self.sub_item,
            self.repetition_item,
        )


class CurrencyBalance(Model):
    currency: Currency
    amount: Money


class Balance(Model):
    contract_account: Identifier
    business_partner: Identifier | None
    key_date: date
    balances: list[CurrencyBalance]
    item_count: int
    include_statistical: bool
    calculation_source: str
    completeness: Literal["complete"] = "complete"
    record_status: Literal["no_records", "records"]


class Account(Model):
    contract_account: Identifier
    approved_name: str | None = None
    business_partners: list[Identifier]
    category: str | None = None


class BreakdownItem(Model):
    document: Identifier
    bp_item: Identifier
    sub_item: Identifier
    repetition_item: Identifier
    open_amount: Money
    currency: Currency
    due_date: date
    statistical: bool
    clearing_status: str


class Breakdown(Model):
    items: list[BreakdownItem]
    total_item_count: int
    truncated: bool


class DunningItem(Model):
    document: Identifier
    due_date: date
    amount: Money
    level: str
    currency: Currency


class DunningNotice(Model):
    run_date: date
    level: str
    amount: Money
    currency: Currency
    reversed: bool


class AccountPartner(Model):
    contract_account: Identifier
    business_partner: Identifier
    company_code: str
    account_name: str


class AccountDetails(Model):
    contract_account: Identifier
    category: str | None = None
    partners: list[AccountPartner]
    record_status: Literal["records", "no_records"]
    calculation_source: str


ItemField = Literal[
    "contract_account",
    "business_partner",
    "company_code",
    "document",
    "bp_item",
    "sub_item",
    "repetition_item",
    "open_amount",
    "due_amount",
    "currency",
    "due_date",
    "statistical",
    "clearing_status",
]
ItemFields = Annotated[list[ItemField], Field(min_length=1, max_length=13)]


class SelectedItem(Model):
    # This branch represents an explicitly projected row, never a complete Item.
    contract_account: Identifier | None = None
    business_partner: Identifier | None = None
    company_code: Annotated[str, Field(pattern=r"^[A-Z0-9]{4}$")] | None = None
    document: Identifier | None = None
    bp_item: Identifier | None = None
    sub_item: Identifier | None = None
    repetition_item: Identifier | None = None
    open_amount: Money | None = None
    due_amount: Money | None = None
    currency: Currency | None = None
    due_date: date | None = None
    statistical: bool | None = None
    clearing_status: Literal["", "9"] | None = None

    @model_serializer(mode="wrap")
    def selected_values(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        return {k: v for k, v in handler(self).items() if k in self.model_fields_set}


class OpenItems(Model):
    contract_account: Identifier
    key_date: date
    items: list[Item | SelectedItem]
    total_item_count: int
    truncated: bool
    calculation_source: str


class AgingBucket(Model):
    bucket: Literal["not_overdue", "1_30", "31_60", "61_90", "over_90"]
    currency: Currency
    amount: Money
    item_count: int


class Aging(Model):
    contract_account: Identifier
    key_date: date
    include_statistical: bool
    buckets: list[AgingBucket]
    record_status: Literal["records", "no_records"]
    calculation_source: str
