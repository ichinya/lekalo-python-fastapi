# lekalo-python-fastapi

Декларативный пакет FastAPI для [Lekalo](https://github.com/ichinya/lekalo). Для `runtime check` он поставляет правила HTTP, а для `scan` — схему наблюдаемых маршрутов. Статический анализ Python-кода, включая декораторы и `include_router`, реализован в [лекало-рантайме Python](https://github.com/ichinya/lekalo-python). Потребитель переносимых правил может использовать любой runtime с поддержкой `http.routes/v1`.

## Portable rules

Select `gh/ichinya/lekalo-python-fastapi` in the component rules. The package supplies `contracts/http.json` for `http.routes/v1`. This opt-in check requires GET /health. The binding describes direct registrations in the listed entry files. See the [runnable compatibility example](examples/runtime-first-check).

## Observed route evidence

`evidence/` is the data-only package for the `fastapi-http` observed
family. Pin it in the project's `lekalo.evidence.json`. The payload keeps
the method, path, native anchors, and registration provenance used by the
public Python scanner. The adapter emits it in Target Protocol 1.4.0 when
the host supplies the selected package pins. The runtime rules package at
the repository root continues to expose portable contract checks.
