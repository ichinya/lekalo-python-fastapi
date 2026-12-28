# lekalo-python-fastapi

Декларативный пакет FastAPI и Pydantic v2 для [Lekalo](https://github.com/ichinya/lekalo). Для `runtime check` он поставляет правила HTTP, а для `scan` — схемы наблюдаемых маршрутов (`fastapi-http`) и статических схем Pydantic v2 (`pydantic-schemas`). Статический анализ Python-кода реализован в [лекало-рантайме Python](https://github.com/ichinya/lekalo-python). Потребитель переносимых правил может использовать любой runtime с поддержкой `http.routes/v1`.

## Portable rules

Select `gh/ichinya/lekalo-python-fastapi` in the component rules. The package supplies `contracts/http.json` for `http.routes/v1`. This opt-in check requires GET /health. The binding describes direct registrations in the listed entry files. See the [runnable compatibility example](examples/runtime-first-check).

## Explicit route provider (0.3.1)

This root package uses the strict, data-only, versioned
`python.decorated-routes/v2` descriptor with explicit router and registration
syntax rather than legacy defaults. Select its immutable Git revision
with `lekalo-python` >=0.3.3 and <1.0.0, pinned to an exact revision.
This preserves literal route paths and rejects routes registered after inclusion.
Previous v1 packages remain available at their immutable Git revisions;
the published example deliberately still tests the 0.2.0 pair.
The new package provides the same health route rule and does not replace
the historical observed Rust scanner's richer evidence.
Run the Python runtime's compatibility fixture against this directory.
The root package is independently selected as `gh/ichinya/lekalo-python-fastapi#<commit>`
and does not require the framework to be installed in the analyzed project.
For a source-level parity test against the previous 0.2.0 data descriptor run
`python3 -B test/compare-providers.py /path/to/lekalo-python`.

## Observed route evidence

`evidence/` is the data-only package for the `fastapi-http` observed
family. Pin it in the project's `lekalo.evidence.json`. The payload keeps
the method, path, native anchors, and registration provenance used by the
public Python scanner. The adapter emits it in Target Protocol 1.4.0 when
the host supplies the selected package pins. The runtime rules package at
the repository root continues to expose portable contract checks.

## Observed Pydantic v2 schema evidence

`evidence-pydantic/` is the opt-in, data-only evidence package for the
`pydantic-schemas` observed family (`id: "lekalo-python-pydantic"`). Pin it
in `lekalo.evidence.json` to extract static Pydantic v2 `BaseModel` schemas
(inheritance, `Field(...)` constraints, aliases, nested/optional types,
`Enum`/`Literal`, strict-vs-coerced validation preserving `bool` vs `int`,
explicit default kinds) and handler input/output bindings (`parameter`,
`return-annotation`, FastAPI `response_model=...`) with cross-file source
closures and zero Python execution. Computed defaults, `default_factory`,
custom validators, lookalikes, local shadows, and unresolvable annotations
record explicit `native_uncertainty` and `coverage: "partial"`.
