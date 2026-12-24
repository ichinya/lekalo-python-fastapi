"""Test actual legacy and explicit route descriptors against a candidate reader."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
def read(path):
    return json.loads(path.read_bytes())
def pack(path):
    manifest = read(path / "lekalo.package.json")
    return {"id": manifest["id"], "version": manifest["version"],
            "rules": read(path / manifest["rules"])}
def check(runtime, rules, source):
    request = {"protocol": "lekalo/runtime/v1", "request_id": "fastapi-compare", "operation": "check",
               "input": {"component": "api", "files": [{"path": "main.py", "content": source}],
                         "rules": rules}}
    response = json.loads(subprocess.check_output([sys.executable, "-B", str(runtime / "runtime/check.py")],
                                                   input=json.dumps(request).encode()))
    assert response["request_id"] == request["request_id"]
    assert response["protocol"] == request["protocol"]
    return response["result"]
def main(runtime):
    old = {"id": "lekalo-python-fastapi", "version": "0.2.0", "rules": read(ROOT / "test/legacy-http.json")}
    new = pack(ROOT)
    fixture = read(ROOT / "test/portable-contract.json")
    mounted = fixture["valid"] + ("\nfrom fastapi import APIRouter\n"
                                  "r=APIRouter(prefix='/v1')\n"
                                  "@r.get('/other')\ndef other(): pass\n"
                                  "app.include_router(r,prefix='/api')\n")
    for source, expected in ((fixture["valid"], [{"method":"GET","path":"/health"}]),
                             (fixture["invalid"], []),
                             (mounted, [{"method":"GET","path":"/api/v1/other"},
                                        {"method":"GET","path":"/health"}])):
        for p in (old, new):
            result = check(runtime, [p], source)
            assert result == {"state":"complete","facts":{p["id"]:{"health-route":{"routes":expected}}}}, result
        assert check(runtime, [], source) == {"state":"complete", "facts":{}}
    for source in (mounted + "\n@app.api_route('/unknown',methods=['GET'])\ndef unknown(): pass\n",
                   mounted + "\nregistered=app.add_api_route('/unknown',other)\n",
                   mounted.replace("prefix='/v1'", "prefix=PREFIX")):
        for p in (old, new):
            assert check(runtime, [p], source) == {"state":"partial","facts":{}}
    print("legacy and explicit route package parity, absence, and strict refusal: PASS")
if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    main(parser.parse_args().runtime.resolve())
