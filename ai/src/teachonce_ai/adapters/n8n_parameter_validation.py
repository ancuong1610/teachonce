"""Static checks for exported n8n descriptors; never evaluates expressions or loads resources."""

import json
import math
from typing import Any

from teachonce_ai.field_references import (
    find_expressions,
    is_compiler_field_expression,
    is_expression_string,
    is_field_reference,
)


def validate_parameters(properties, parameters, version, root=None, path="parameters"):
    defaults = {prop["name"]: prop["default"] for prop in properties if "default" in prop}
    values = {**defaults, **parameters}
    root = values if root is None else root
    active = {}
    for prop in properties:
        if _visible(prop, values, root, version):
            active.setdefault(prop["name"], []).append(prop)
    errors = []
    for name, value in parameters.items():
        if name not in active:
            errors.append(f"Unknown parameter: {name}")
            continue
        alternatives = [
            _value_errors(prop, value, version, root, f"{path}.{name}")
            for prop in active[name]
        ]
        if all(alternatives):
            errors.extend(alternatives[0])
    for name, props in active.items():
        if (name not in parameters and any(p.get("required") for p in props)
                and values.get(name) in (None, "", [], {})):
            errors.append(f"Required parameter: {path}.{name}")
    return errors


def _visible(prop, values, root, version):
    for mode, conditions in prop.get("displayOptions", {}).items():
        if mode not in {"show", "hide"}:
            raise ValueError("Unsupported display condition")
        matches = []
        for name, choices in conditions.items():
            value = version if name == "@version" else (
                root.get(name[1:]) if name.startswith("/") else values.get(name)
            )
            if not isinstance(choices, list):
                raise ValueError("Unsupported display condition")
            matches.append(any(_matches_display_condition(value, choice) for choice in choices))
        if mode == "show" and not all(matches):
            return False
        if mode == "hide" and any(matches):
            return False
    return True


def _matches_display_condition(value, choice):
    if not isinstance(choice, dict):
        return value == choice
    condition = choice.get("_cnd")
    if not isinstance(condition, dict) or len(condition) != 1:
        raise ValueError("Unsupported display condition")
    if "gte" in condition:
        return value >= condition["gte"]
    if "lt" in condition:
        return value < condition["lt"]
    if "between" in condition:
        bounds = condition["between"]
        if not isinstance(bounds, dict) or set(bounds) != {"from", "to"}:
            raise ValueError("Unsupported display condition")
        return bounds["from"] <= value <= bounds["to"]
    raise ValueError("Unsupported display condition")


def _value_errors(
    prop, value, version, root, path, *, allow_compiler_expressions: bool = False
):
    kind = prop.get("type")
    invalid = [f"Invalid value: {path} ({kind or 'schema unavailable'})"]
    if (
        is_expression_string(value)
        and not is_field_reference(value)
        and not (allow_compiler_expressions and is_compiler_field_expression(value))
    ):
        return [f"Expression validation unavailable: {path}"]
    if kind == "boolean":
        return [] if type(value) is bool else invalid
    if kind == "number":
        options = prop.get("typeOptions", {})
        valid = type(value) in (int, float) and math.isfinite(value)
        return [] if valid and options.get("minValue", -math.inf) <= value <= options.get(
            "maxValue", math.inf
        ) else invalid
    if kind == "string":
        return [] if isinstance(value, str) and (value or not prop.get("required")) else invalid
    if kind in {"object", "array"}:
        return [] if isinstance(value, dict if kind == "object" else list) else invalid
    if kind == "assignmentCollection":
        if (not isinstance(value, dict) or set(value) != {"assignments"}
                or not isinstance(value["assignments"], list)):
            return invalid
        errors = []
        for assignment in value["assignments"]:
            if (not isinstance(assignment, dict)
                    or set(assignment) - {"id", "name", "type", "value"}
                    or not isinstance(assignment.get("name"), str)
                    or not assignment["name"].strip()
                    or is_expression_string(assignment["name"])
                    or "value" not in assignment
                    or assignment.get("type") not in (
                        "string", "number", "boolean", "object", "array"
                    )):
                errors.extend(invalid)
                continue
            errors.extend(_value_errors(
                {"type": assignment["type"]},
                assignment["value"],
                version,
                root,
                path,
                allow_compiler_expressions=True,
            ))
        return errors
    if kind in {"options", "multiOptions"}:
        options = prop.get("options", [])
        allowed = [option["value"] for option in options if "value" in option]
        if not allowed:
            return [] if kind == "multiOptions" and value == [] else [
                f"Dynamic options cannot be verified: {path}"
            ]
        selected = value if kind == "multiOptions" else [value]
        return [] if isinstance(selected, list) and all(x in allowed for x in selected) else invalid
    if kind == "collection":
        if not isinstance(value, dict):
            return invalid
        return validate_parameters(prop.get("options", []), value, version, root, path)
    if kind == "resourceLocator":
        if set(value) != {"value"} or not isinstance(value["value"], str):
            return invalid
        return [] if (
            not is_expression_string(value["value"]) or is_field_reference(value["value"])
        ) else [
            f"Expression validation unavailable: {path}.value"
        ]
    if kind == "resourceMapper":
        return [] if (
            isinstance(value, dict)
            and isinstance(value.get("mappingMode"), str)
            and isinstance(value.get("value"), dict)
        ) else invalid
    if kind == "fixedCollection":
        if not isinstance(value, dict):
            return invalid
        groups = {option["name"]: option for option in prop.get("options", [])}
        errors = []
        for name, nested in value.items():
            if name not in groups:
                errors.append(f"Unknown collection: {path}.{name}")
                continue
            multiple = prop.get("typeOptions", {}).get("multipleValues", False)
            items = nested if multiple else [nested]
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                errors.extend(invalid)
                continue
            for item in items:
                errors.extend(validate_parameters(
                    groups[name].get("values", []), item, version, root, f"{path}.{name}"
                ))
        return errors
    if kind == "json":
        if isinstance(value, str):
            try:
                json.loads(value)
            except ValueError:
                return invalid
        return []
    return [f"Unsupported parameter schema: {path} ({kind})"]


def expressions(value: Any) -> list[str]:
    return find_expressions(
        value, allow_field_references=True, allow_compiler_expressions=True
    )
