"""Exercise both the published health rule and the candidate contract."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
OLD_RUNTIME = "gh/ichinya/lekalo-python#b412fa8b822652c0fd31bfd5e90291ba9c8c86d7"
RELEASE_RULES = "gh/ichinya/lekalo-python-fastapi#1d31bb9b7e44de78a00eca410ec821981099dcb9"
RUNTIME = json.loads((ROOT / "test/portable-contract.json").read_bytes())["runtime"]


class HealthRoute(unittest.TestCase):
    def runtime(self, *args, exit=0):
        proc = subprocess.run([os.environ.get("LEKALO_BIN", "lekalo"), "--json", "runtime", *args],
                              cwd=self.project, env=self.env, capture_output=True, timeout=120)
        self.assertEqual(proc.returncode, exit, proc.stderr or proc.stdout)
        return json.loads(proc.stderr if exit else proc.stdout)

    def test_published(self):
        self.exercise(False)

    def test_candidate(self):
        self.exercise(True)

    def exercise(self, candidate):
        temp = tempfile.TemporaryDirectory(prefix="fastapi-compat-")
        self.addCleanup(temp.cleanup)
        scratch = Path(temp.name)
        self.project = scratch / "project"
        shutil.copytree(ROOT / "examples/runtime-first-check", self.project)
        self.env = dict(os.environ, LEKALO_PACKAGE_HOME=str(scratch / "cache"))
        for key in ("LEKALO_PROJECT", "LEKALO_SERVICES"):
            self.env.pop(key, None)
        settings = self.project / "lekalo.yaml"
        config = settings.read_text(encoding="utf-8")
        self.assertIn(RELEASE_RULES, config)
        self.assertIn(OLD_RUNTIME, config)
        if candidate:
            self.assertRegex(RUNTIME, r"^gh/ichinya/lekalo-python#[0-9a-f]{40}$")
            config = config.replace(RELEASE_RULES, json.dumps("path:" + str(ROOT))).replace(OLD_RUNTIME, RUNTIME)
            settings.write_bytes(config.encode())
        locked = self.runtime("lock")["lock"]["components"]["api"]
        runtime = locked["runtime"]["package"]
        self.assertEqual(runtime["revision"], (RUNTIME if candidate else OLD_RUNTIME).split("#")[1])
        self.assertEqual(runtime["manifest"]["version"], "0.3.3" if candidate else "0.2.0")
        rule = locked["rules"][0]
        self.assertEqual(rule["manifest"]["version"], "0.3.1" if candidate else "0.2.0")
        if not candidate:
            self.assertEqual(rule["revision"], RELEASE_RULES.split("#")[1])
        self.runtime("lock", "--offline")
        check = ("check", "--component", "api")
        export = ("export", "--component", "api", "--package", "lekalo-python-fastapi", "--rule", "health-route")
        self.runtime(*check)
        contract = self.runtime(*export)["contract"]
        self.assertEqual(contract["package"], "lekalo-python-fastapi")
        self.assertEqual(contract["rule"], "health-route")
        self.assertEqual(contract["fact"]["routes"], [{"method": "GET", "path": "/health"}])

        source = self.project / "app/main.py"
        original = source.read_bytes()
        lock = self.project / "lekalo.runtime.lock"
        before = lock.read_bytes()
        if candidate:
            for path in (b"health", b"//health", b"/health/"):
                source.write_bytes(original.replace(b"/health", path))
                for operation in (check, export):
                    failure = self.runtime(*operation, exit=1)
                    self.assert_failed_rule(failure)
                    self.assertNotIn("contract", failure)
                self.assertEqual(lock.read_bytes(), before)
        source.write_bytes(original.replace(b"/health", b"/ready"))
        self.assert_failed_rule(self.runtime(*check, exit=1))

        if candidate:
            settings.write_bytes(config.replace(RUNTIME, OLD_RUNTIME).encode())
            self.assertEqual(self.runtime("lock", exit=5)["diagnostics"][0]["data"]["detail"],
                             "rules-runtime-incompatible")
            self.assertEqual(lock.read_bytes(), before)

        stub = scratch / "declarations_only.py"
        stub.write_text("""import json, sys
request = json.load(sys.stdin)
result = {"id": "declarations-only", "version": "1.0.0", "rules_api": ["lekalo/contract-rules/v1"],
          "capabilities": ["source.declarations/v1"], "operations": ["check"]}
json.dump({"protocol": request["protocol"], "request_id": request["request_id"], "result": result}, sys.stdout)
""", encoding="utf-8")
        command = "\n".join(["    runtime:", "      command:"] +
                            ["        - " + json.dumps(s) for s in (sys.executable, str(stub))])
        config = re.sub(r"^    target_version: .*\n", "", config, flags=re.MULTILINE)
        settings.write_bytes(re.sub(r"^    runtime: .*$", lambda _: command, config, flags=re.MULTILINE).encode())
        self.assertEqual(self.runtime("lock", exit=5)["diagnostics"][0]["data"]["detail"],
                         "rules-capability-missing")
        self.assertEqual(lock.read_bytes(), before)

    def assert_failed_rule(self, result):
        first = result["diagnostics"][0]
        self.assertEqual(first["id"], "runtime.rule-failed")
        self.assertEqual(first["data"]["rule"], "health-route")


if __name__ == "__main__":
    unittest.main()
