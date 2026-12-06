"""Read-only SAP evidence collector. Does not enable production MCP tools."""

import argparse
import json
import os
import ssl
from datetime import date
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

import httpx

from sap_fica_mcp.domain.balances import calculate
from sap_fica_mcp.domain.models import BalanceRequest
from sap_fica_mcp.sap.normalization import balance_item
from sap_fica_mcp.sap.urls import CONTRACT, DUNNING, LINE_ITEMS
from sap_fica_mcp.settings import Settings


def inventory(raw: bytes) -> dict:
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper() or b"\x00" in raw:
        raise ValueError("Unsupported XML declarations/encoding")
    root = ET.fromstring(raw)
    result = {"entities": [], "entity_sets": [], "operations": []}
    for node in root.iter():
        kind = node.tag.rsplit("}", 1)[-1]
        if kind == "EntityType":
            result["entities"].append(
                {
                    **node.attrib,
                    "keys": [n.attrib for n in node.iter() if n.tag.endswith("}PropertyRef")],
                    "properties": [n.attrib for n in node if n.tag.endswith("}Property")],
                    "navigation": [n.attrib for n in node if n.tag.endswith("}NavigationProperty")],
                }
            )
        elif kind == "EntitySet":
            result["entity_sets"].append(node.attrib)
        elif kind in ("Function", "Action", "FunctionImport"):
            result["operations"].append(
                {"kind": kind, **node.attrib, "parameters": [n.attrib for n in node]}
            )
    if not result["entity_sets"]:
        raise ValueError("No entity sets in metadata")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key-date", type=date.fromisoformat, default=date(2026, 11, 11))
    parser.add_argument("--output", type=Path, default=Path("artifacts/sap-validation"))
    args = parser.parse_args()
    os.umask(0o077)
    args.output.mkdir(parents=True, exist_ok=True)
    settings = Settings()
    context = ssl.create_default_context(cafile=settings.sap_ca_bundle_path)
    context.load_cert_chain(
        settings.sap_client_cert_path, settings.sap_client_key_path, password=lambda: ""
    )
    results = {}

    def fetch(client, label, path, params, accept):
        try:
            with client.stream(
                "GET",
                settings.sap_base_url.rstrip("/") + path,
                params={"sap-client": settings.sap_client, **params},
                headers={"Accept": accept, "Accept-Encoding": "identity"},
            ) as response:
                results[label] = {"http_status": response.status_code}
                print(label, "HTTP", response.status_code)
                if response.status_code != 200:
                    return None
                raw = bytearray()
                for chunk in response.iter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 2_000_000:
                        raise ValueError("Response exceeds 2 MB")
                return bytes(raw)
        except (httpx.HTTPError, ValueError) as error:
            results.setdefault(label, {})["error"] = type(error).__name__
            print(label, type(error).__name__)
            return None

    with httpx.Client(
        verify=context, trust_env=False, follow_redirects=False, timeout=20
    ) as client:
        for label, root in [
            ("contract", CONTRACT),
            ("dunning", DUNNING),
            ("line_items", LINE_ITEMS),
        ]:
            name = label + "_metadata"
            raw = fetch(client, name, root + "$metadata", {}, "application/xml")
            if raw is not None:
                try:
                    results[name]["inventory"] = inventory(raw)
                    (args.output / (name + ".xml")).write_bytes(raw)
                except (ET.ParseError, ValueError) as error:
                    results[name]["error"] = type(error).__name__

        raw = fetch(
            client,
            "account",
            CONTRACT + "ContractAccount('20000140')",
            {"$select": "ContractAccount"},
            "application/json",
        )
        if raw is not None:
            try:
                results["account"]["scope_matches"] = (
                    json.loads(raw).get("ContractAccount") == "20000140"
                )
            except (ValueError, AttributeError):
                results["account"]["error"] = "Invalid JSON entity"

        # Exact parameter set from the user's successful live request.
        parameters = {
            "BusinessPartner": "'1000586'",
            "CAContract": "''",
            "ClearedDocItemsAreSelected": "false",
            "StatisticalDocItemsAreSelected": "true",
            "DocOpenItemReconstructionDate": args.key_date.isoformat(),
            "InstlmntPlnOriglDocItmsAreSeld": "false",
            "CollvBillOriglDocItmsAreSeld": "false",
            "CAMainTransaction": "''",
            "CASubTransaction": "''",
            "CAStatisticalItemCode": "''",
            "CAClearingReason": "''",
            "CompanyCode": "'1000'",
        }
        for field in (
            "DocumentDate",
            "PostingDate",
            "NetDueDate",
            "CashDiscountDueDate",
            "DeferralDate",
            "ClearingDate",
        ):
            parameters["From" + field] = "0001-01-01"
            parameters["To" + field] = "9999-12-31"
        path = (
            CONTRACT
            + "ContractAccount('20000140')/SAP__self.RetrieveAccountBalance("
            + ",".join(f"{k}={v}" for k, v in parameters.items())
            + ")"
        )
        raw = fetch(client, "balance", path, {}, "application/json")
        if raw is not None:
            try:
                payload = json.loads(raw, parse_float=Decimal)
                if payload.get("@odata.nextLink"):
                    raise ValueError("Paged result requires further validation")
                rows = payload["value"]
                if any(
                    (r["ContractAccount"], r["BusinessPartner"], r["CompanyCode"])
                    != ("20000140", "1000586", "1000")
                    for r in rows
                ):
                    raise ValueError("Response scope mismatch")
                items = [balance_item(row, company_code="1000") for row in rows]
                summaries = {}
                for statistical in (False, True):
                    request = BalanceRequest(
                        contract_account="20000140",
                        business_partner="1000586",
                        key_date=args.key_date,
                        include_statistical=statistical,
                    )
                    for due in (False, True):
                        name = f"{'due' if due else 'open'}_statistical_{statistical}"
                        summaries[name] = calculate(
                            request, items, "Live diagnostic; not MCP tool execution", due=due
                        ).model_dump(mode="json")
                results["balance"]["summaries"] = summaries
                results["balance"]["returned_items"] = len(items)
            except Exception as error:
                results["balance"]["error"] = type(error).__name__

    results["limitations"] = [
        "Direct SAP probes, not end-to-end live MCP tests.",
        "Dunning and line-item metadata collection does not validate business reads.",
        "Payment/document service roots are not configured; no guessed URLs queried.",
        "Production MCP tools remain disabled. Reconcile totals with SAP GUI separately.",
    ]
    report = args.output / "report.json"
    report.write_text(json.dumps(results, indent=2) + "\n")
    print("Report:", report)
    return int(
        any(
            isinstance(v, dict)
            and (v.get("http_status") != 200 or "error" in v or v.get("scope_matches") is False)
            for v in results.values()
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
