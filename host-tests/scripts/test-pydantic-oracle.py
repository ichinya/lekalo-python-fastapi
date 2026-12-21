#!/usr/bin/env python3
"""Bounded Pydantic v2 oracle check for lekalo-python-fastapi#1.

Runs ONLY in the test harness against a pinned Pydantic v2 installation.
Verifies that the production Rust scanner (`lekalo-target-python`) extracts the
same static schema subset as real Pydantic v2 `model_fields`, `model_json_schema`,
and `model_validate` coercion/strictness/bool-vs-int behavior — WITHOUT ever
executing project code inside the scanner.
"""

from __future__ import annotations

import argparse
import enum
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pydantic
from pydantic import ValidationError


def find_subschema(prop: dict[str, Any], defs: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Unwrap nullable anyOf([inner, {type: null}]) from Pydantic v2 JSON Schema."""
    if "anyOf" in prop:
        non_null = [b for b in prop["anyOf"] if b != {"type": "null"}]
        has_null = len(non_null) < len(prop["anyOf"])
        if has_null and len(non_null) == 1:
            inner = dict(non_null[0])
            for k, v in prop.items():
                if k != "anyOf" and k not in inner:
                    inner[k] = v
            return inner, True
    return prop, False


def resolve_ref(schema: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    if "allOf" in schema and len(schema["allOf"]) == 1 and isinstance(schema["allOf"][0], dict):
        return resolve_ref(schema["allOf"][0], defs)
    if "$ref" in schema and isinstance(schema["$ref"], str):
        prefix = "#/$defs/"
        if schema["$ref"].startswith(prefix):
            return defs[schema["$ref"][len(prefix) :]]
    return schema


def run_static_scanner(adapter: Path, project_dir: Path) -> dict[str, Any]:
    profile = {
        "id": "oracle",
        "mode": "observed",
        "target": "python",
        "readRoots": [{"kind": "tree", "path": "src"}],
        "exclusions": [],
        "provenance": {
            "origin": "declared",
            "revision": "pydantic-oracle",
            "disposition": "public-fixture",
        },
    }
    pins = {
        "pydantic-schemas": {
            "package_digest": "sha256:" + "a" * 64,
            "schema_digest": "sha256:" + "b" * 64,
        }
    }
    request = {
        "protocol": "lekalo.target/v1",
        "protocol_version": "1.4.0",
        "request_id": "req-" + "9" * 64,
        "operation": "scan",
        "project_root": ".",
        "target": "python",
        "profile": "oracle",
    }
    proc = subprocess.run(
        [
            str(adapter),
            "--lekalo-project-profile-json",
            json.dumps(profile),
            "--lekalo-evidence-pins-json",
            json.dumps(pins),
        ],
        cwd=str(project_dir),
        input=json.dumps(request),
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"scanner failed ({proc.returncode}): {proc.stderr}\n{proc.stdout}")
    envelope = json.loads(proc.stdout)
    assert envelope["status"] == "ok", envelope
    return envelope


def assert_model_matches_oracle(cls: type[pydantic.BaseModel], static_payload: dict[str, Any]) -> None:
    model_name = cls.__name__
    assert static_payload["name"] == model_name
    assert static_payload["strict"] == bool(cls.model_config.get("strict", False)), model_name

    # Field names and declaration order must match Pydantic v2 model_fields exactly.
    oracle_fields = cls.model_fields
    static_fields = {f["name"]: f for f in static_payload["fields"]}
    assert [f["name"] for f in static_payload["fields"]] == list(oracle_fields.keys()), (
        f"{model_name}: field order mismatch"
    )

    json_schema = cls.model_json_schema(by_alias=False)
    defs = json_schema.get("$defs", {})
    props = json_schema.get("properties", {})
    required_set = set(json_schema.get("required", []))

    for field_name, field_info in oracle_fields.items():
        sf = static_fields[field_name]
        # Requiredness and default_kind parity
        is_req = field_info.is_required()
        assert sf["required"] == is_req, f"{model_name}.{field_name}: required mismatch"
        assert (field_name in required_set) == is_req, f"{model_name}.{field_name}: json_schema required mismatch"

        if is_req:
            assert sf["default_kind"] == "none", f"{model_name}.{field_name}: expected default_kind=none"
            assert "default_value" not in sf
        elif field_info.default is None:
            assert sf["default_kind"] == "literal-none", f"{model_name}.{field_name}: expected default_kind=literal-none"
            assert "default_value" not in sf
        else:
            assert sf["default_kind"] == "literal", f"{model_name}.{field_name}: expected default_kind=literal"
            expected_default = (
                field_info.default.value
                if isinstance(field_info.default, enum.Enum)
                else field_info.default
            )
            assert sf["default_value"] == expected_default, (
                f"{model_name}.{field_name}: default {sf['default_value']!r} != {expected_default!r}"
            )

        # Per-field strictness parity against Pydantic v2 metadata + model_config
        meta_strict = [
            getattr(m, "strict", None)
            for m in field_info.metadata
            if getattr(m, "strict", None) is not None
        ]
        oracle_field_strict = (
            meta_strict[-1] if meta_strict else bool(cls.model_config.get("strict", False))
        )
        assert sf["strict"] == oracle_field_strict, (
            f"{model_name}.{field_name}: strict {sf['strict']!r} != {oracle_field_strict!r}"
        )

        # Alias & description parity (in Pydantic v2, `alias` also populates validation_alias and serialization_alias)
        assert sf.get("alias") == field_info.alias, f"{model_name}.{field_name}: alias mismatch"
        effective_val_alias = (
            sf.get("validation_alias") if sf.get("validation_alias") is not None else sf.get("alias")
        )
        effective_ser_alias = (
            sf.get("serialization_alias") if sf.get("serialization_alias") is not None else sf.get("alias")
        )
        if isinstance(field_info.validation_alias, str) or field_info.validation_alias is None:
            assert effective_val_alias == field_info.validation_alias, (
                f"{model_name}.{field_name}: validation_alias {effective_val_alias!r} != {field_info.validation_alias!r}"
            )
        assert effective_ser_alias == field_info.serialization_alias, (
            f"{model_name}.{field_name}: serialization_alias {effective_ser_alias!r} != {field_info.serialization_alias!r}"
        )
        assert sf.get("description") == field_info.description

        # Nullability, primitive/enum/literal/nested/list types, and Field constraints vs model_json_schema
        raw_prop = props[field_name]
        inner_prop, oracle_nullable = find_subschema(raw_prop, defs)
        assert sf["nullable"] == oracle_nullable, f"{model_name}.{field_name}: nullable mismatch"

        st = sf["type"]
        resolved = resolve_ref(inner_prop, defs)
        if st["kind"] == "primitive":
            assert resolved.get("type") == st["primitive"], (
                f"{model_name}.{field_name}: primitive {st['primitive']!r} != {resolved.get('type')!r}"
            )
        elif st["kind"] == "literal":
            if "enum" in resolved:
                assert resolved["enum"] == st["values"]
            else:
                assert [resolved["const"]] == st["values"]
        elif st["kind"] == "enum":
            assert resolved.get("enum") == st["values"], f"{model_name}.{field_name}: enum values mismatch"
        elif st["kind"] == "model":
            assert resolved.get("title") == st["model_name"], f"{model_name}.{field_name}: nested model mismatch"
        elif st["kind"] == "list":
            assert resolved.get("type") == "array"
            assert resolved["items"].get("type") == st["item"]["primitive"]

        constraints = sf.get("constraints", {})
        constraint_map = {
            "min_length": "minLength",
            "max_length": "maxLength",
            "pattern": "pattern",
            "ge": "minimum",
            "le": "maximum",
            "gt": "exclusiveMinimum",
            "lt": "exclusiveMaximum",
            "multiple_of": "multipleOf",
        }
        for static_key, schema_key in constraint_map.items():
            if static_key in constraints:
                assert inner_prop.get(schema_key) == constraints[static_key], (
                    f"{model_name}.{field_name}.{static_key}: {constraints[static_key]!r} != {inner_prop.get(schema_key)!r}"
                )
            else:
                assert schema_key not in inner_prop, (
                    f"{model_name}.{field_name}: oracle has constraint {schema_key}={inner_prop[schema_key]!r} missing from static evidence"
                )


def assert_strict_and_bool_int_semantics(schemas_mod: Any) -> None:
    """Verify Pydantic v2 runtime strictness and bool-vs-int rules match static flags."""
    CreateOrder = schemas_mod.CreateOrder
    StrictOrderOut = schemas_mod.StrictOrderOut

    valid_create = {
        "entityId": 10,
        "sku": "SKU-001",
        "orderQty": "5",  # coerced int (strict=False)
        "is_rush": False,
        "active": "true",  # coerced bool (strict=False)
        "shipping": {"entityId": 2, "city": "Berlin"},
    }
    parsed = CreateOrder.model_validate(valid_create)
    assert parsed.id == 10
    assert parsed.qty == 5
    assert parsed.active is True

    # StrictInt rejects bool AND string (preserves bool vs int distinction).
    for bad_id in (True, "10"):
        try:
            CreateOrder.model_validate({**valid_create, "entityId": bad_id})
            raise AssertionError(f"expected StrictInt rejection for {bad_id!r}")
        except ValidationError:
            pass

    # StrictBool rejects int 1 and string "true".
    for bad_rush in (1, "true"):
        try:
            CreateOrder.model_validate({**valid_create, "is_rush": bad_rush})
            raise AssertionError(f"expected StrictBool rejection for {bad_rush!r}")
        except ValidationError:
            pass

    # Model-level strict=True (StrictOrderOut) rejects coercion and bool-as-int / int-as-bool.
    out = StrictOrderOut.model_validate({"entityId": 7, "total": 99, "paid": True})
    assert out.model_dump(by_alias=True)["orderTotal"] == 99
    for bad in (
        {"entityId": 7, "total": "99", "paid": True},
        {"entityId": 7, "total": True, "paid": True},
        {"entityId": 7, "total": 99, "paid": 1},
    ):
        try:
            StrictOrderOut.model_validate(bad)
            raise AssertionError(f"expected strict model rejection for {bad!r}")
        except ValidationError:
            pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--expected-pydantic-version", default=None)
    parser.add_argument("--fixture", default=None)
    args = parser.parse_args()

    if args.expected_pydantic_version:
        assert pydantic.__version__ == args.expected_pydantic_version, (
            f"expected pydantic=={args.expected_pydantic_version}, got {pydantic.__version__}"
        )
    else:
        assert pydantic.__version__.startswith("2."), f"expected Pydantic v2, got {pydantic.__version__}"

    script_dir = Path(__file__).resolve().parent
    repo = script_dir.parent
    fixture = Path(args.fixture) if args.fixture else repo / "tests/fixtures/python-scan/pydantic"
    suffix = ".exe" if os.name == "nt" else ""
    adapter = Path(
        os.environ.get(
            "LEKALO_PYTHON_ADAPTER_BIN",
            str(repo / f"tests/external/lekalo-python/target/debug/lekalo-target-python{suffix}"),
        )
    )
    assert adapter.is_file(), f"missing adapter binary: {adapter}"

    with tempfile.TemporaryDirectory(prefix="lekalo-pydantic-oracle-") as tmp:
        project_dir = Path(tmp)
        shutil.copytree(fixture / "src", project_dir / "src")
        # Plant a side-effect trap to prove the production scanner NEVER executes project Python code.
        (project_dir / "src/billing/trap.py").write_text(
            'raise RuntimeError("production scanner must never execute project Python code")\n',
            encoding="utf-8",
        )

        envelope = run_static_scanner(adapter, project_dir)
        group = next(g for g in envelope["result"]["evidence_groups"] if g["family"] == "pydantic-schemas")
        assert group["coverage"] == "complete", envelope["evidence"]["native_uncertainty"]
        static_models = {
            f["payload"]["name"]: f["payload"]
            for f in group["facts"]
            if f["payload"]["kind"] == "model"
        }

        # Now import ONLY billing.base and billing.schemas in the test harness against real Pydantic v2.
        sys.path.insert(0, str(project_dir / "src"))
        try:
            base_mod = importlib.import_module("billing.base")
            schemas_mod = importlib.import_module("billing.schemas")
        finally:
            sys.path.pop(0)

        for cls in (
            base_mod.EntityBase,
            schemas_mod.Address,
            schemas_mod.CreateOrder,
            schemas_mod.StrictOrderOut,
        ):
            assert cls.__name__ in static_models
            assert_model_matches_oracle(cls, static_models[cls.__name__])

        assert_strict_and_bool_int_semantics(schemas_mod)

    print(
        json.dumps(
            {
                "ok": True,
                "gate": "pydantic-v2-oracle",
                "pydanticVersion": pydantic.__version__,
                "modelsChecked": 4,
                "zeroScannerExecutionProven": True,
            }
        )
    )


if __name__ == "__main__":
    main()
