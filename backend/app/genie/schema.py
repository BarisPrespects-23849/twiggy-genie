"""Compact a published MCP input schema into the JSON Schema subset we send to a model.

The public MCP schemas are never changed. For the model we:
- inline local $refs ($defs) so no reference resolution is needed;
- collapse Optional (anyOf [X, null]) to X: optional fields are simply not required;
- keep only keywords that carry meaning for the model (types, enums, bounds, descriptions, required);
- drop titles, defaults, examples and $schema, which cost tokens and teach nothing.
"""

from typing import Any

KEEP = {
    "type", "description", "enum", "properties", "required", "items", "minimum", "maximum",
    "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength", "minItems", "maxItems", "format",
}  # fmt: skip


class SchemaError(ValueError):
    pass


def compact(schema: dict[str, Any]) -> dict[str, Any]:
    defs = schema.get("$defs", {}) or schema.get("definitions", {})
    return _walk(schema, defs, depth=0)


def _resolve(ref: str, defs: dict[str, Any]) -> dict[str, Any]:
    for prefix in ("#/$defs/", "#/definitions/"):
        if ref.startswith(prefix) and ref[len(prefix) :] in defs:
            return defs[ref[len(prefix) :]]
    raise SchemaError(f"unresolvable $ref {ref!r}")


def _walk(node: Any, defs: dict[str, Any], depth: int) -> Any:
    if depth > 20:
        raise SchemaError("schema nesting too deep (recursive $ref?)")
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        merged = {**_resolve(node["$ref"], defs), **{k: v for k, v in node.items() if k != "$ref"}}
        return _walk(merged, defs, depth + 1)
    for key in ("anyOf", "oneOf"):
        if key in node:
            variants = [v for v in node[key] if not (isinstance(v, dict) and v.get("type") == "null")]
            rest = {k: v for k, v in node.items() if k != key}
            if len(variants) == 1:
                return _walk({**variants[0], **rest}, defs, depth + 1)
            out = {k: v for k, v in _walk(rest, defs, depth + 1).items()}
            out["anyOf"] = [_walk(v, defs, depth + 1) for v in variants]
            return out
    if isinstance(node.get("type"), list):  # ["string", "null"] -> "string"
        types = [t for t in node["type"] if t != "null"]
        node = {**node, "type": types[0] if len(types) == 1 else types}

    out: dict[str, Any] = {}
    for k, v in node.items():
        if k not in KEEP:
            continue
        if k == "properties":
            out[k] = {name: _walk(sub, defs, depth + 1) for name, sub in v.items()}
        elif k == "items":
            out[k] = _walk(v, defs, depth + 1)
        elif k == "description":
            out[k] = " ".join(str(v).split())
        else:
            out[k] = v
    if out.get("type") == "object" and "properties" not in out:
        out["properties"] = {}
    return out
