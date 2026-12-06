"""Inspect supplied XML offline; generate evidence, never enable SAP endpoints."""

import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree as ET

from sap_fica_mcp.sap.metadata import inspect_metadata
from sap_fica_mcp.sap.read_specs import FILES, SPECS

NS = {"e": "http://docs.oasis-open.org/odata/ns/edm"}


def inventory(path):
    xml = path.read_bytes()
    inspect_metadata(xml)
    root = ET.fromstring(xml)
    schema = root.find(".//e:Schema", NS)
    types = {}
    for entity in schema.findall("e:EntityType", NS):
        types[entity.get("Name")] = {
            "keys": [p.get("Name") for p in entity.findall("e:Key/e:PropertyRef", NS)],
            "properties": {p.get("Name"): dict(p.attrib) for p in entity.findall("e:Property", NS)},
            "navigation": {
                p.get("Name"): dict(p.attrib) for p in entity.findall("e:NavigationProperty", NS)
            },
        }
    return {
        "file": str(path),
        "sha256": hashlib.sha256(xml).hexdigest(),
        "namespace": schema.get("Namespace"),
        "types": types,
        "entities": {
            e.get("Name"): e.get("EntityType").rsplit(".", 1)[-1]
            for e in schema.findall("e:EntityContainer/e:EntitySet", NS)
        },
        "excluded_actions": [e.get("Name") for e in schema.findall("e:Action", NS)],
        "published_service_root": None,
    }


def main():
    reports = {name: inventory(Path("xmlmetadat") / file) for name, file in FILES.items()}
    roots = json.loads(Path("examples/sap-read-services.json").read_text())
    for service, report in reports.items():
        report["published_service_root"] = roots.get(service)
    contracts = {}
    for name, spec in SPECS.items():
        report = reports[spec.service]
        entity_type = report["entities"][spec.entity]
        parent = report["types"][entity_type]
        data_type = entity_type
        if spec.parameterized:
            assert parent["keys"] == ["P_DisplayCurrency"]
            nav = parent["navigation"]["Set"]
            assert nav["ContainsTarget"] == "true"
            data_type = nav["Type"].removeprefix("Collection(").removesuffix(")").rsplit(".", 1)[-1]
        data = report["types"][data_type]
        fields = tuple(dict.fromkeys((*spec.fields, *data["keys"])))
        contracts[name] = {
            "namespace": report["namespace"],
            "entity_type": entity_type,
            "data_type": data_type,
            "keys": data["keys"],
            "properties": {key: data["properties"][key] for key in fields},
            "parameter": parent if spec.parameterized else None,
            "metadata_sha256": report["sha256"],
        }
    Path("docs/supplied-metadata-inventory.json").write_text(json.dumps(reports, indent=2) + "\n")
    Path("src/sap_fica_mcp/sap/read_contracts.json").write_text(
        json.dumps(contracts, indent=2) + "\n"
    )
    import asyncio
    from types import SimpleNamespace

    from mcp.server.fastmcp import FastMCP

    from sap_fica_mcp.mcp.read_tools import register_read_tools

    async def schema_report():
        server = FastMCP("offline schema report")
        adapters = SimpleNamespace(ready=set(SPECS), registered=set())
        service = SimpleNamespace(adapter=SimpleNamespace(read_services=adapters))
        register_read_tools(server, service, lambda: None)
        return {
            "mode": "offline_supplied_metadata",
            "live_sap_validated": False,
            "tools": [
                tool.model_dump(mode="json", exclude_none=True)
                for tool in await server.list_tools()
            ],
        }

    Path("docs/extended-mcp-tool-schemas.json").write_text(
        json.dumps(asyncio.run(schema_report()), indent=2) + "\n"
    )
    print(f"Inspected {len(reports)} XML files; compiled {len(contracts)} reviewed GET contracts.")


if __name__ == "__main__":
    main()
