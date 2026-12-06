"""Offline CSDL inspection. Evidence collection never enables a production tool."""

from dataclasses import dataclass
from xml.etree import ElementTree as ET
from sap_fica_mcp.domain.errors import SAPDataValidationError


@dataclass(frozen=True)
class Metadata:
    entities: dict[str, str]
    keys: dict[str, tuple[str, ...]]
    navigation: dict[str, tuple[str, ...]]
    bound_functions: dict[str, tuple[tuple[str, str], ...]]


def inspect_metadata(xml: bytes) -> Metadata:
    if (
        len(xml) > 2_000_000
        or b"<!DOCTYPE" in xml.upper()
        or b"<!ENTITY" in xml.upper()
        or b"\x00" in xml
    ):
        raise SAPDataValidationError()
    try:
        root = ET.fromstring(xml)  # no DTD/entity/UTF-16 input accepted above
        entities = {}
        keys = {}
        navigation = {}
        functions = {}
        for node in root.iter():
            local = node.tag.rsplit("}", 1)[-1]
            if local == "EntitySet":
                entities[node.attrib["Name"]] = node.attrib["EntityType"]
            elif local == "EntityType":
                name = node.attrib["Name"]
                keys[name] = tuple(
                    child.attrib["Name"]
                    for child in node.iter()
                    if child.tag.rsplit("}", 1)[-1] == "PropertyRef"
                )
                navigation[name] = tuple(
                    child.attrib["Name"]
                    for child in node
                    if child.tag.rsplit("}", 1)[-1] == "NavigationProperty"
                )
            elif local == "Function" and node.attrib.get("IsBound") == "true":
                functions[node.attrib["Name"]] = tuple(
                    (child.attrib["Name"], child.attrib["Type"])
                    for child in node
                    if child.tag.rsplit("}", 1)[-1] == "Parameter"
                )
        if not entities:
            raise ValueError("No entity sets")
        return Metadata(entities, keys, navigation, functions)
    except (ET.ParseError, KeyError, ValueError):
        raise SAPDataValidationError() from None
