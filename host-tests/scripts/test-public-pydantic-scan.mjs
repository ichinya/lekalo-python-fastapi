#!/usr/bin/env node
// Pydantic issue #1: public CLI, actual confined Python adapter; all app sources are synthetic.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { cpSync, existsSync, mkdtempSync, readFileSync, realpathSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

assert(process.argv.length === 2 || (process.argv.length === 3 && process.argv[2] === '--validate-contracts'));
const contractMode = process.argv.includes('--validate-contracts');
const scriptDir = dirname(fileURLToPath(import.meta.url));
const repo = resolve(scriptDir, '..');
const evidencePackage = process.env.LEKALO_PYDANTIC_EVIDENCE_PACKAGE ?? resolve(repo, '..', 'evidence-pydantic');
const fastapiEvidencePackage = process.env.LEKALO_FASTAPI_EVIDENCE_PACKAGE ?? resolve(repo, '..', 'evidence');
const schemas = process.env.LEKALO_TEST_CONTRACTS ?? join(repo, 'contracts');
const suffix = process.platform === 'win32' ? '.exe' : '';
const binary = process.env.LEKALO_BIN ?? join(repo, `target/debug/lekalo${suffix}`);
const adapter = process.env.LEKALO_PYTHON_ADAPTER_BIN ?? join(repo, `tests/external/lekalo-python/target/debug/lekalo-target-python${suffix}`);

const parent = realpathSync(tmpdir());
const root = mkdtempSync(join(parent, 'lekalo-public-pydantic-'));
const profile = {
  id: 'standalone',
  mode: 'observed',
  target: 'python',
  readRoots: [{ kind: 'tree', path: 'src' }],
  exclusions: [],
  provenance: { origin: 'declared', revision: 'pydantic-public-gate', disposition: 'public-fixture' },
};

const sha256 = (bytes) => 'sha256:' + createHash('sha256').update(bytes).digest('hex');

function cli(args, expected = 0, cwd = root) {
  const env = { ...process.env };
  delete env.LEKALO_PROJECT;
  const result = spawnSync(binary, ['--json', ...args], {
    cwd,
    env,
    encoding: 'utf8',
    timeout: 120_000,
    maxBuffer: 16 * 1024 * 1024,
  });
  assert.ifError(result.error);
  assert.equal(result.status, expected, `${args.join(' ')}\n${result.stdout}\n${result.stderr}`);
  return JSON.parse(result.stdout.trim() || result.stderr.trim());
}

function inventory(path) {
  return readdirSync(path, { withFileTypes: true })
    .sort((a, b) => a.name.localeCompare(b.name))
    .flatMap((entry) => entry.isDirectory()
      ? inventory(join(path, entry.name)).map(([p, d]) => [`${entry.name}/${p}`, d])
      : [[entry.name, createHash('sha256').update(readFileSync(join(path, entry.name))).digest('hex')]]);
}

function validateContracts(index, pin) {
  const require = createRequire(process.env.LEKALO_AJV_NODE_PATH ? `${process.env.LEKALO_AJV_NODE_PATH}/` : import.meta.url);
  assert.equal(require('ajv/package.json').version, '8.20.0');
  const Ajv = require('ajv/dist/2020.js').default;
  const ajv = new Ajv({ strict: true, allErrors: true });
  const schema = (name) => JSON.parse(readFileSync(join(schemas, `${name}.json`), 'utf8'));

  const indexValidator = ajv.compile(schema('observed-index.schema.v1.3.0'));
  assert(indexValidator(index), JSON.stringify(indexValidator.errors));

  const payloadSchema = JSON.parse(readFileSync(join(evidencePackage, 'payload.schema.json'), 'utf8'));
  const payloadValidator = ajv.compile(payloadSchema);
  const group = index.evidence_groups.find((g) => g.family === 'pydantic-schemas');
  assert(group);
  for (const record of group.facts) {
    assert(payloadValidator(record.fact.payload), JSON.stringify(payloadValidator.errors));
  }

  // Negative payload check: unknown field rejected under additionalProperties: false.
  const badPayload = structuredClone(group.facts[0].fact.payload);
  badPayload.extra = true;
  assert.equal(payloadValidator(badPayload), false);

  const request = {
    protocol: 'lekalo.target/v1',
    protocol_version: '1.4.0',
    operation: 'scan',
    project_root: '.',
    target: 'python',
    profile: profile.id,
    request_id: `req-${'0'.repeat(64)}`,
  };
  const raw = spawnSync(adapter, [
    '--lekalo-project-profile-json', JSON.stringify(profile),
    '--lekalo-evidence-pins-json', JSON.stringify({
      'pydantic-schemas': { package_digest: pin.package_digest, schema_digest: pin.schema_digest },
    }),
  ], { cwd: root, input: JSON.stringify(request), encoding: 'utf8', timeout: 20_000, maxBuffer: 16 * 1024 * 1024 });
  assert.ifError(raw.error);
  assert.equal(raw.status, 0, raw.stderr);
  const wire = JSON.parse(raw.stdout);
  const wireValidator = ajv.compile(schema('target-protocol.schema.v1.4.0'));
  assert(wireValidator(wire), JSON.stringify(wireValidator.errors));
}

try {
  const fixture = join(repo, 'tests/fixtures/python-scan/pydantic');
  cpSync(join(fixture, 'src'), join(root, 'src'), { recursive: true });
  writeFileSync(join(root, 'pyproject.toml'), '[project]\nname="pydantic-fixture"\nversion="0.0.0"\n');
  const sourceBefore = inventory(join(root, 'src'));

  cli(['init', '--adopt', '--target', 'python', '--project-id', 'pydantic_billing', '--project', '.']);
  if (!existsSync(join(root, 'lekalo/modules/billing'))) {
    cli(['module', 'new', 'billing', '--project', '.']);
  }
  cpSync(join(fixture, 'entities.yaml'), join(root, 'lekalo/modules/billing/entities.yaml'));
  const modelBefore = inventory(join(root, 'lekalo'));

  const runScan = () => cli([
    'scan', '--target', 'python', '--profile', 'standalone', '--project', '.',
    '--', adapter, '--lekalo-project-profile-json', JSON.stringify(profile),
  ]);

  // 1. Disabled provider (no lekalo.evidence.json) preserves the generic Python scan.
  const genericSummary = runScan();
  assert.equal(genericSummary.status, 'valid');
  const indexPath = join(root, '.lekalo/import/observed/index.json');
  const genericIndex = JSON.parse(readFileSync(indexPath, 'utf8'));
  assert.equal(genericIndex.schema_version, 'lekalo/observed-index/v1.1.0');
  assert.equal(genericIndex.evidence_groups, undefined);

  // 2. Enable opt-in Pydantic evidence package via lekalo.evidence.json.
  const packageDir = join(root, 'pydantic-evidence');
  cpSync(evidencePackage, packageDir, { recursive: true });
  const packFiles = Object.fromEntries(
    ['lekalo.package.json', 'payload.schema.json'].map((file) => [file, sha256(readFileSync(join(packageDir, file)))]),
  );
  const pin = {
    source: 'path:pydantic-evidence',
    package_digest: sha256(JSON.stringify(packFiles)),
    schema_digest: packFiles['payload.schema.json'],
  };
  const producerDigest = sha256(readFileSync(adapter));
  writeFileSync(join(root, 'lekalo.evidence.json'), JSON.stringify({
    schema: 'lekalo/evidence-config/v1',
    scans: [{
      target: 'python',
      profile: 'standalone',
      producer: genericIndex.adapter,
      program_digest: producerDigest,
      entry_digest: producerDigest,
      families: { 'pydantic-schemas': pin },
    }],
  }));

  // 3. Deterministic repeat scans with Pydantic provider enabled.
  const cold = runScan();
  assert.equal(cold.status, 'valid');
  const bytes = readFileSync(indexPath);
  runScan();
  assert.deepEqual(readFileSync(indexPath), bytes, 'repeat Pydantic scan must be byte-identical');
  const index = JSON.parse(bytes);
  assert.equal(index.schema_version, 'lekalo/observed-index/v1.3.0');
  if (contractMode) validateContracts(index, pin);

  assert.equal(index.evidence_groups.length, 1);
  const [group] = index.evidence_groups;
  assert.equal(group.family, 'pydantic-schemas');
  assert.equal(group.coverage, 'complete');

  const models = new Map(
    group.facts.filter((r) => r.fact.payload.kind === 'model').map((r) => [r.fact.payload.name, r]),
  );
  assert.deepEqual([...models.keys()].sort(), ['Address', 'CreateOrder', 'EntityBase', 'StrictOrderOut']);

  const createOrder = models.get('CreateOrder');
  assert.deepEqual(
    createOrder.fact.sources.map((s) => s.path),
    ['src/billing/base.py', 'src/billing/schemas.py'],
  );
  const fields = new Map(createOrder.fact.payload.fields.map((f) => [f.name, f]));

  // Inheritance, constraints, aliases, nested/optional, strict vs coerced, bool vs int, defaults.
  assert.equal(fields.get('id').required, true);
  assert.equal(fields.get('id').strict, true);
  assert.equal(fields.get('id').alias, 'entityId');
  assert.deepEqual(fields.get('id').constraints, { ge: 1 });
  assert.deepEqual(fields.get('id').type, { kind: 'primitive', primitive: 'integer', strict: true });

  assert.deepEqual(fields.get('sku').constraints, {
    max_length: 16,
    min_length: 3,
    pattern: '^[A-Z0-9-]+$',
  });
  assert.equal(fields.get('sku').default_kind, 'none');
  assert.equal(fields.get('sku').required, true);

  assert.equal(fields.get('qty').validation_alias, 'orderQty');
  assert.equal(fields.get('qty').strict, false);
  assert.equal(fields.get('qty').default_kind, 'literal');
  assert.equal(fields.get('qty').default_value, 1);

  assert.deepEqual(fields.get('is_rush').type, { kind: 'primitive', primitive: 'boolean', strict: true });
  assert.equal(fields.get('is_rush').strict, true);
  assert.deepEqual(fields.get('active').type, { kind: 'primitive', primitive: 'boolean', strict: false });
  assert.equal(fields.get('active').strict, false);

  assert.equal(fields.get('note').nullable, true);
  assert.equal(fields.get('note').required, false);
  assert.equal(fields.get('note').default_kind, 'literal-none');
  assert.equal(fields.get('note').default_value, undefined);

  assert.deepEqual(fields.get('channel').type, { kind: 'literal', values: ['web', 'api'] });
  assert.equal(fields.get('status').type.kind, 'enum');
  assert.deepEqual(fields.get('status').type.values, ['open', 'paid', 'cancelled']);
  assert.equal(fields.get('status').default_kind, 'literal');
  assert.equal(fields.get('status').default_value, 'open');
  assert.equal(fields.get('shipping').type.kind, 'model');
  assert.equal(fields.get('shipping').type.model_name, 'Address');

  const strictOut = models.get('StrictOrderOut');
  assert.equal(strictOut.fact.payload.strict, true);
  const outFields = new Map(strictOut.fact.payload.fields.map((f) => [f.name, f]));
  assert.equal(outFields.get('total').strict, true);
  assert.equal(outFields.get('total').serialization_alias, 'orderTotal');
  assert.equal(outFields.get('paid').strict, true);
  assert.equal(outFields.get('paid').type.primitive, 'boolean');

  // Handler bindings connect create_order input/output models with full cross-file source closure.
  const handlerSymbol = index.symbols.find((s) => s.id === 'billing.handlers.create_order');
  assert(handlerSymbol);
  const bindings = group.facts.filter((r) => r.fact.payload.kind === 'handler-binding');
  assert.equal(bindings.length, 3);
  assert(bindings.every((b) => b.fact.subject === handlerSymbol.stable_key));
  const responseBinding = bindings.find((b) => b.fact.payload.source === 'response-model');
  assert(responseBinding);
  assert.deepEqual(
    responseBinding.fact.sources.map((s) => s.path),
    ['src/billing/base.py', 'src/billing/handlers.py', 'src/billing/routes.py', 'src/billing/schemas.py'],
  );

  // 4. Proposal -> stale refusal -> confirm -> audit -> validate -> existing views.
  const propose = () => cli(['bindings', 'propose', '--project', '.']).proposals
    .find((p) => p.symbol === 'billing.handlers.create_order');
  const proposed = propose();
  assert(proposed);
  assert.equal(proposed.ambiguous, false);

  const basePath = join(root, 'src/billing/base.py');
  const baseOriginal = readFileSync(basePath, 'utf8');
  writeFileSync(basePath, baseOriginal.replace('ge=1', 'ge=2'));
  cli(['bindings', 'confirm', proposed.proposal, '--project', '.'], 1);
  assert.deepEqual(readFileSync(indexPath), bytes, 'stale base-model confirmation must refuse without writing');
  writeFileSync(basePath, baseOriginal);

  cli(['bindings', 'confirm', proposed.proposal, '--project', '.']);
  cli(['bindings', 'audit', '--project', '.']);
  cli(['validate', '--strict', '--project', '.']);

  for (const command of [['observe', 'inspect'], ['observe', 'impact'], ['inspect'], ['impact'], ['context']]) {
    const out = cli([
      ...command,
      'billing.handlers.create_order',
      ...(command[0] === 'context' ? ['--budget', '4000'] : []),
      '--project', '.',
    ]);
    assert(out && typeof out === 'object', `${command.join(' ')} returned valid JSON`);
  }

  // Zero mutation of canonical model and source tree.
  assert.deepEqual(inventory(join(root, 'lekalo')), modelBefore);
  assert.deepEqual(inventory(join(root, 'src')), sourceBefore);

  // 5. Mutating ONLY base.py (Field constraint ge=1 -> ge=2) while schemas.py and handlers.py stay byte-identical
  // invalidates the dependent schema evidence and confirmed binding.
  writeFileSync(basePath, baseOriginal.replace('ge=1', 'ge=2'));
  const staleAudit = cli(['bindings', 'audit', '--project', '.'], 1);
  assert(
    staleAudit.diagnostics.some((d) => d.id === 'observed.stale-binding' && d.data?.symbol === 'billing.handlers.create_order'),
    JSON.stringify(staleAudit),
  );
  for (const unchanged of ['billing/schemas.py', 'billing/handlers.py', 'billing/routes.py']) {
    assert.deepEqual(
      inventory(join(root, 'src')).find(([p]) => p === unchanged),
      sourceBefore.find(([p]) => p === unchanged),
      `${unchanged} stayed byte-identical`,
    );
  }
  // Rescan reflects the new inherited constraint ge=2 on CreateOrder.
  runScan();
  const updatedIndex = JSON.parse(readFileSync(indexPath, 'utf8'));
  const updatedCreateOrder = updatedIndex.evidence_groups[0].facts.find(
    (r) => r.fact.payload.kind === 'model' && r.fact.payload.name === 'CreateOrder',
  );
  assert.deepEqual(
    updatedCreateOrder.fact.payload.fields.find((f) => f.name === 'id').constraints,
    { ge: 2 },
  );
  writeFileSync(basePath, baseOriginal);

  // 6. Negative fixtures: dynamic default, default_factory, validators, unresolvable annotation, lookalike -> partial + uncertainty.
  const schemasPath = join(root, 'src/billing/schemas.py');
  const schemasOriginal = readFileSync(schemasPath, 'utf8');
  for (const [label, extra, expectedDetail] of [
    ['dynamic-default', 'def make_token() -> str:\n    return "x"\nclass DynModel(EntityBase):\n    token: str = make_token()\n', 'pydantic-dynamic-default'],
    ['default-factory', 'class FactoryModel(EntityBase):\n    items: list[str] = Field(default_factory=list)\n', 'pydantic-default-factory'],
    ['custom-validator', 'from pydantic import field_validator\nclass ValModel(EntityBase):\n    code: str\n    @field_validator("code")\n    @classmethod\n    def check_code(cls, v: str) -> str:\n        return v\n', 'pydantic-custom-validator'],
    ['unresolvable-annotation', 'from mystery_pkg import OpaqueType\nclass BadAnn(EntityBase):\n    data: OpaqueType\n', 'pydantic-unresolvable-annotation'],
    ['lookalike', 'from fake_orm import BaseModel as FakeBase\nclass NotPydantic(FakeBase):\n    x: int\n', 'pydantic-lookalike-model'],
  ]) {
    writeFileSync(schemasPath, `${schemasOriginal}\n${extra}`);
    runScan();
    const negIndex = JSON.parse(readFileSync(indexPath, 'utf8'));
    assert.equal(negIndex.evidence_groups[0].coverage, 'partial', `${label} must stay partial`);
    assert(
      negIndex.native_uncertainty.some((u) => u.detail === expectedDetail),
      `${label}: expected ${expectedDetail}, got ${JSON.stringify(negIndex.native_uncertainty)}`,
    );
    if (label === 'dynamic-default') {
      const dyn = negIndex.evidence_groups[0].facts.find((r) => r.fact.payload.name === 'DynModel');
      const token = dyn.fact.payload.fields.find((f) => f.name === 'token');
      assert.equal(token.default_kind, 'dynamic');
      assert.equal(token.required, false);
    }
    if (label === 'custom-validator') {
      const val = negIndex.evidence_groups[0].facts.find((r) => r.fact.payload.name === 'ValModel');
      assert(val.fact.payload.limitations.includes('validators-uninterpreted'));
    }
  }
  writeFileSync(schemasPath, schemasOriginal);

  // 7. Combined FastAPI + Pydantic scan emits both evidence families cleanly with shared handler native identity.
  if (existsSync(fastapiEvidencePackage)) {
    const fastapiDir = join(root, 'fastapi-evidence');
    cpSync(fastapiEvidencePackage, fastapiDir, { recursive: true });
    const fastapiFiles = Object.fromEntries(
      ['lekalo.package.json', 'payload.schema.json'].map((file) => [file, sha256(readFileSync(join(fastapiDir, file)))]),
    );
    const fastapiPin = {
      source: 'path:fastapi-evidence',
      package_digest: sha256(JSON.stringify(fastapiFiles)),
      schema_digest: fastapiFiles['payload.schema.json'],
    };
    writeFileSync(join(root, 'lekalo.evidence.json'), JSON.stringify({
      schema: 'lekalo/evidence-config/v1',
      scans: [{
        target: 'python',
        profile: 'standalone',
        producer: genericIndex.adapter,
        program_digest: producerDigest,
        entry_digest: producerDigest,
        http_projection: 'fastapi-http',
        families: {
          'fastapi-http': fastapiPin,
          'pydantic-schemas': pin,
        },
      }],
    }));
    const fastapiPolicy = {
      schema: 'lekalo/framework-policy',
      version: 1,
      providers: [{ id: 'fastapi', state: 'enabled' }],
    };
    rmSync(indexPath, { force: true });
    cli([
      'scan', '--target', 'python', '--profile', 'standalone', '--project', '.',
      '--', adapter,
      '--lekalo-project-profile-json', JSON.stringify(profile),
      '--lekalo-framework-policy-json', JSON.stringify(fastapiPolicy),
    ]);
    const combined = JSON.parse(readFileSync(indexPath, 'utf8'));
    assert.deepEqual(
      combined.evidence_groups.map((g) => g.family),
      ['fastapi-http', 'pydantic-schemas'],
    );
    assert(combined.evidence_groups.every((g) => g.coverage === 'complete'));
    assert.equal(combined.endpoints.length, 1);
    assert.equal(combined.endpoints[0].method, 'POST');
    assert.equal(combined.endpoints[0].path, '/orders');
    const pydGroup = combined.evidence_groups.find((g) => g.family === 'pydantic-schemas');
    const respBinding = pydGroup.facts.find(
      (r) => r.fact.payload.kind === 'handler-binding' && r.fact.payload.source === 'response-model',
    );
    assert.equal(respBinding.fact.subject, combined.endpoints[0].http_evidence.handler_native);
  }

  console.log(JSON.stringify({
    ok: true,
    gate: 'public-pydantic-scan',
    models: models.size,
    handlerBindings: bindings.length,
    canonicalPreserved: true,
    crossFileBaseInvalidation: true,
    staleConfirmationRefused: true,
    negativePartialityVerified: true,
    combinedFastApiPydantic: existsSync(fastapiEvidencePackage),
    independentContracts: contractMode,
  }));
} finally {
  const checked = realpathSync(root);
  assert.equal(dirname(checked), parent);
  assert(basename(checked).startsWith('lekalo-public-pydantic-'));
  rmSync(checked, { recursive: true, force: true, maxRetries: 3 });
}
