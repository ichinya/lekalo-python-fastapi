"""Public FastAPI routes, versioned schemas, and migration of confirmed endpoints."""
from copy import deepcopy
import os
from pathlib import Path

from lekalo_evidence import EvidenceCase, PROJECT, digest, load, main


def evidence(raw):
    result = raw.copy()
    if "identity_fields" in result:
        result["identityFields"] = result.pop("identity_fields")
    return result


def observed_scan(index):
    return {
        "schemaVersion": "lekalo/observed-scan/v1.2.0",
        **{key: index[key] for key in ("adapter", "project", "revision", "target", "profile")},
        "symbols": [{
            **{key: s[key] for key in ("id", "kind", "location", "fingerprint", "candidates")},
            "stableKey": s["stable_key"], "mappingConfidence": s["provenance"]["confidence"],
            "evidence": evidence(s["evidence"]),
        } for s in index["symbols"]],
        "endpoints": [{
            **{key: e[key] for key in ("id", "method", "path", "symbol")},
            "httpEvidence": e["http_evidence"],
        } for e in index["endpoints"]],
        "schemas": [], "nativeSymbols": index["native_symbols"],
        "bindingEvidence": [{**b, "evidence": evidence(b["evidence"])} for b in index["binding_evidence"]],
        "nativeUncertainty": index.get("native_uncertainty", []),
    }


def route(wire):
    entries = wire["result"]["entries"]
    return next(e["evidence"]["http_routes"][0] for e in entries if e["evidence"].get("http_routes"))


class FastAPI(EvidenceCase):
    name = "fastapi"
    symbol = "shop.handlers.list_items"

    def check_contracts(self, index):
        self.validate("observed-index", "1.2.0", index)
        wire = self.wire("1.2.0", fastapi=True)
        self.validate("target-protocol", "1.2.0", wire)
        scan = observed_scan(index)
        self.validate("observed-scan", "1.2.0", scan)
        self.validate("observed-index", "1.1.0", {
            **index, "schema_version": "lekalo/observed-index/v1.1.0",
            "identity": "dev.lekalo.observed-index@1.1.0",
        }, accepted=False)
        self.validate("observed-scan", "1.1.0", {
            **scan, "schemaVersion": "lekalo/observed-scan/v1.1.0",
        }, accepted=False)
        self.validate("target-protocol", "1.1.0", {**wire, "protocol_version": "1.1.0"}, accepted=False)
        for key, value in [("operation_id", None), ("extra", True),
                           ("sources", [route(wire)["sources"][0]] * 65)]:
            malformed = deepcopy(wire)
            route(malformed)[key] = value
            self.validate("target-protocol", "1.2.0", malformed, accepted=False)

    def migration(self, source, package):
        confirmed = self.index.read_bytes()
        before = load(self.index)
        pin = self.pin(package, "fastapi-evidence")
        self.configure(before["adapter"], {"fastapi-http": pin}, fastapi=True)
        original = source.read_bytes()
        source.write_bytes(original + b"\napp.add_api_route(dynamic_path,list_items)\n")
        refused = self.scan(fastapi=True, expected=1)
        self.assertIn("evidence-http-migration-required",
                      [d.get("data", {}).get("detail") for d in refused["diagnostics"]])
        self.assertEqual(self.index.read_bytes(), confirmed)
        source.write_bytes(original)
        self.scan(fastapi=True)
        migrated = load(self.index)
        self.assertEqual(migrated["schema_version"], "lekalo/observed-index/v1.3.0")
        if self.contracts:
            self.validate("observed-index", "1.3.0", migrated)
        self.assertEqual(migrated["endpoints"], before["endpoints"])
        group = migrated["evidence_groups"][0]
        self.assertEqual(group["coverage"], "complete")
        self.assertEqual(len(group["facts"]), len(before["endpoints"]))
        handler = next(s for s in migrated["symbols"] if s["id"] == self.symbol)
        self.assertEqual(handler["status"], "confirmed")
        self.assertEqual(handler["state"], "current")
        self.audit()

    def test_public_scan(self):
        self.adopt("fastapi_shop", {"shop": {file: file for file in (
            "bindings.yaml", "commands.yaml", "entities.yaml",
        )}})
        cold, index = self.repeated_scan(fastapi=True)
        self.assertEqual(cold["endpoints"], 2)
        original_index = self.index.read_bytes()
        self.assertEqual(index["schema_version"], "lekalo/observed-index/v1.2.0")
        if self.contracts:
            self.check_contracts(index)
        self.assertEqual(sorted(e["path"] for e in index["endpoints"]), ["/api/v1/items", "/public/items"])
        handler = next(s for s in index["symbols"] if s["id"] == self.symbol)
        for endpoint in index["endpoints"]:
            self.assertEqual(endpoint["http_evidence"]["handler_native"], handler["stable_key"])
        self.scan(expected=1)
        self.assertEqual(self.index.read_bytes(), original_index)
        proposed = self.propose()
        self.assertIsNotNone(proposed)
        self.assertIs(proposed["ambiguous"], False)
        source = self.src / "shop/main.py"
        original = source.read_bytes()
        source.write_bytes(original + b"\n# registration source drift\n")
        self.cli("observe", "confirm", self.symbol, *PROJECT, expected=1)
        self.assertEqual(self.index.read_bytes(), original_index)
        source.write_bytes(original)
        self.confirm(proposed)
        self.audit()
        package = os.environ.get("LEKALO_FASTAPI_EVIDENCE_PACKAGE")
        if package:
            self.migration(source, Path(package))
        self.cli("validate", "--strict", *PROJECT)
        self.queries()
        self.check_unchanged()

        source.write_bytes(original.replace(b"/api", b"/changed", 1))
        self.audit(expected=1)
        self.scan(fastapi=True)
        changed = self.propose()
        self.assertIsNotNone(changed)
        self.assertNotEqual(changed["proposal"], proposed["proposal"])
        accepted = self.index.read_bytes()
        source.write_bytes(source.read_bytes() + b"\n# changed after proposal review\n")
        refused = self.confirm(changed, expected=1)
        self.assertIn("bindings.plan-mismatch", [d["id"] for d in refused["diagnostics"]])
        self.assertEqual(self.index.read_bytes(), accepted)
        self.scan(fastapi=True)
        self.confirm(self.propose())
        self.audit()

        source.write_bytes(source.read_bytes() + b"\napp.add_api_route(dynamic_path,list_items)\n")
        self.scan(fastapi=True)
        self.confirm(self.propose())
        partial = self.cli("observe", "inspect", self.symbol, *PROJECT)
        self.assertEqual(partial["completeness"], "incomplete")
        self.assertTrue(any(u["kind"] == "framework-route" and u["path"] == "src/shop/main.py"
                            for u in partial["native_uncertainty"]))

        source.write_bytes(source.read_bytes() + b"\ndef clear_routes(value=app.routes.clear()): pass\n")
        self.scan(fastapi=True)
        self.check_stale("state-stale")
        self.assertEqual(digest((self.src / "shop/handlers.py").read_bytes()), self.originals["shop/handlers.py"])
        self.assertEqual(load(self.index)["endpoints"], [])
        self.assertIsNone(self.propose())

        source.write_bytes(b"from fastapi import FastAPI\napp=FastAPI()\n")
        (self.src / "shop/routes.py").write_bytes(b"from .handlers import list_items\n")
        self.scan(fastapi=True)
        self.audit(expected=1)
        self.assertIsNone(self.propose())
        self.report(endpoints=cold["endpoints"], canonicalPreserved=True, crossFileFreshness=True,
                    staleConfirmationRefused=True, removedEndpointRefused=True,
                    independentContracts=self.contracts, genericMigration=bool(package))


if __name__ == "__main__":
    main()
