"""Public Pydantic model evidence and combined FastAPI response bindings."""
from pathlib import Path

from lekalo_evidence import EvidenceCase, digest, load, main, package

OWNER = Path(__file__).resolve().parents[2]


def fields(model):
    return {f["name"]: f for f in model["payload"]["fields"]}


def model_in(index, name):
    return next(row["fact"] for row in index["evidence_groups"][0]["facts"]
                if row["fact"]["payload"].get("name") == name)


class Pydantic(EvidenceCase):
    name = "pydantic"
    symbol = "billing.handlers.create_order"

    def check_fields(self, models):
        order = models["CreateOrder"]
        self.assertEqual([s["path"] for s in order["sources"]],
                         ["src/billing/base.py", "src/billing/schemas.py"])
        props = fields(order)
        self.assertIs(props["id"]["required"], True)
        self.assertEqual(props["id"]["alias"], "entityId")
        self.assertEqual(props["id"]["constraints"], {"ge": 1})
        for key, primitive, strict in [
            ("id", "integer", True), ("is_rush", "boolean", True), ("active", "boolean", False),
        ]:
            self.assertIs(props[key]["strict"], strict)
            self.assertEqual(props[key]["type"], {
                "kind": "primitive", "primitive": primitive, "strict": strict,
            })
        self.assertEqual(props["sku"]["constraints"], {
            "max_length": 16, "min_length": 3, "pattern": "^[A-Z0-9-]+$",
        })
        self.assertEqual(props["sku"]["default_kind"], "none")
        self.assertIs(props["sku"]["required"], True)
        self.assertEqual(props["qty"]["validation_alias"], "orderQty")
        self.assertIs(props["qty"]["strict"], False)
        self.assertEqual(props["qty"]["default_kind"], "literal")
        self.assertIs(type(props["qty"]["default_value"]), int)
        self.assertEqual(props["qty"]["default_value"], 1)
        self.assertIs(props["note"]["nullable"], True)
        self.assertIs(props["note"]["required"], False)
        self.assertEqual(props["note"]["default_kind"], "literal-none")
        self.assertNotIn("default_value", props["note"])
        self.assertEqual(props["channel"]["type"], {"kind": "literal", "values": ["web", "api"]})
        self.assertEqual(props["status"]["type"]["kind"], "enum")
        self.assertEqual(props["status"]["type"]["values"], ["open", "paid", "cancelled"])
        self.assertEqual(props["status"]["default_kind"], "literal")
        self.assertEqual(props["status"]["default_value"], "open")
        self.assertEqual(props["shipping"]["type"]["kind"], "model")
        self.assertEqual(props["shipping"]["type"]["model_name"], "Address")
        output = models["StrictOrderOut"]
        self.assertIs(output["payload"]["strict"], True)
        result = fields(output)
        self.assertIs(result["total"]["strict"], True)
        self.assertEqual(result["total"]["serialization_alias"], "orderTotal")
        self.assertIs(result["paid"]["strict"], True)
        self.assertEqual(result["paid"]["type"]["primitive"], "boolean")

    def check_partial(self, index, detail):
        if detail == "pydantic-dynamic-default":
            token = fields(model_in(index, "DynModel"))["token"]
            self.assertEqual(token["default_kind"], "dynamic")
            self.assertIs(token["required"], False)
        if detail == "pydantic-custom-validator":
            limitations = model_in(index, "ValModel")["payload"]["limitations"]
            self.assertIn("validators-uninterpreted", limitations)

    def check_combined(self, fastapi):
        self.configure(self.producer, {
            "fastapi-http": self.pin(fastapi, "fastapi-evidence"),
            "pydantic-schemas": self.pinned,
        }, fastapi=True)
        self.index.unlink()
        self.scan(fastapi=True)
        combined = load(self.index)
        groups = combined["evidence_groups"]
        self.assertEqual([g["family"] for g in groups], ["fastapi-http", "pydantic-schemas"])
        self.assertTrue(all(g["coverage"] == "complete" for g in groups))
        endpoint, = combined["endpoints"]
        self.assertEqual(endpoint["method"], "POST")
        self.assertEqual(endpoint["path"], "/orders")
        response = next(row["fact"] for row in groups[1]["facts"]
                        if row["fact"]["payload"]["kind"] == "handler-binding"
                        and row["fact"]["payload"]["source"] == "response-model")
        self.assertEqual(response["subject"], endpoint["http_evidence"]["handler_native"])

    def test_public_scan(self):
        self.adopt("pydantic_billing", {"billing": {"entities.yaml": "entities.yaml"}})
        index, facts = self.enable("pydantic-schemas", package("PYDANTIC", OWNER / "evidence-pydantic"))
        models = {f["payload"]["name"]: f for f in facts if f["payload"]["kind"] == "model"}
        self.assertEqual(sorted(models), ["Address", "CreateOrder", "EntityBase", "StrictOrderOut"])
        self.check_fields(models)
        handler = next(s for s in index["symbols"] if s["id"] == self.symbol)
        bindings = [f for f in facts if f["payload"]["kind"] == "handler-binding"]
        self.assertEqual(len(bindings), 3)
        self.assertTrue(all(b["subject"] == handler["stable_key"] for b in bindings))
        response = next(b for b in bindings if b["payload"]["source"] == "response-model")
        self.assertEqual([s["path"] for s in response["sources"]], [
            "src/billing/base.py", "src/billing/handlers.py", "src/billing/routes.py", "src/billing/schemas.py",
        ])
        base = self.src / "billing/base.py"
        original = base.read_bytes()
        changed = original.replace(b"ge=1", b"ge=2", 1)
        self.check_confirmation(base, changed)
        self.queries()
        self.check_unchanged()

        base.write_bytes(changed)
        self.check_stale()
        for name in ("billing/schemas.py", "billing/handlers.py", "billing/routes.py"):
            self.assertEqual(digest((self.src / name).read_bytes()), self.originals[name])
        self.scan()
        updated = model_in(load(self.index), "CreateOrder")
        self.assertEqual(fields(updated)["id"]["constraints"], {"ge": 2})
        base.write_bytes(original)

        self.partial(self.src / "billing/schemas.py", {
            "pydantic-dynamic-default": (
                'def make_token() -> str:\n    return "x"\nclass DynModel(EntityBase):\n'
                '    token: str = make_token()\n'
            ),
            "pydantic-default-factory": (
                "class FactoryModel(EntityBase):\n    items: list[str] = Field(default_factory=list)\n"
            ),
            "pydantic-custom-validator": (
                'from pydantic import field_validator\nclass ValModel(EntityBase):\n    code: str\n'
                '    @field_validator("code")\n    @classmethod\n'
                '    def check_code(cls, v: str) -> str:\n        return v\n'
            ),
            "pydantic-unresolvable-annotation": (
                "from mystery_pkg import OpaqueType\nclass BadAnn(EntityBase):\n    data: OpaqueType\n"
            ),
            "pydantic-lookalike-model": (
                "from fake_orm import BaseModel as FakeBase\nclass NotPydantic(FakeBase):\n    x: int\n"
            ),
        })
        fastapi = package("FASTAPI", OWNER / "evidence")
        if fastapi.exists():
            self.check_combined(fastapi)
        self.check_unchanged()
        self.report(models=len(models), handlerBindings=len(bindings), canonicalPreserved=True,
                    crossFileBaseInvalidation=True, staleConfirmationRefused=True,
                    negativePartialityVerified=True, combinedFastApiPydantic=fastapi.exists(),
                    independentContracts=self.contracts)


if __name__ == "__main__":
    main()
