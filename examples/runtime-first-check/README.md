# First runtime check

Run from this directory on Linux with Python 3.13 available as `python3`,
the Lekalo CLI and the confinement prerequisites in the
[external runtimes guide](https://github.com/ichinya/lekalo/blob/main/docs/external-runtimes.md).

| Component | Required fact | Extractor | Rule |
| --- | --- | --- | --- |
| `api` in `app/` | `http.routes/v1` with `routes[].method` and `routes[].path` | `lekalo-python` on Python 3.13 | `lekalo-python-fastapi` checks `health-route` |

The Git pins identify release tags `v0.1.1` and `v0.1.0` respectively.
Both commits declare package version `0.2.0` in their manifests.
The Python runtime parses the FastAPI declaration as source. Running this
check requires neither a FastAPI installation nor an HTTP server.

```sh
lekalo --json runtime lock
lekalo --json runtime lock --offline
lekalo --json runtime check --component api
lekalo --json runtime export --component api --package lekalo-python-fastapi --rule health-route
```

The export identifies the locked rules package and includes a route with
`method: GET` and `path: /health` under `contract.fact.routes`.
In a scratch copy, change `/health` to `/ready` and repeat the check.
It reports `runtime.rule-failed` for `health-route`. Use the same lock
for both checks so the source edit is the only changed input.

If the selected runtime cannot provide `http.routes/v1`, record that
component and capability as an extraction gap. For instance, a runtime
that only advertises declarations is incompatible with these rules and
`runtime lock` reports `rules-capability-missing`. A supported extractor
that returns routes without `GET /health` reaches the rule and fails it.

To check changes to this rules package, run the integration test from the
package root. Set `LEKALO_BIN` to an absolute path when the CLI is outside PATH.

```sh
node --test tests/portable-runtime.test.mjs
```

The test exercises the published example and then selects rules from the
working tree with the same pinned runtime.
