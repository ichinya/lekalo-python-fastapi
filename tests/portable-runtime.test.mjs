import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const example = fileURLToPath(new URL('../examples/runtime-first-check/', import.meta.url));
const rulesRoot = fileURLToPath(new URL('../', import.meta.url));
const oldRuntime = 'gh/ichinya/lekalo-python#b412fa8b822652c0fd31bfd5e90291ba9c8c86d7';
const candidateRuntime = JSON.parse(readFileSync(join(rulesRoot, 'test/portable-contract.json'), 'utf8')).runtime;
const releaseRules = 'gh/ichinya/lekalo-python-fastapi#1d31bb9b7e44de78a00eca410ec821981099dcb9';

for (const candidate of [false, true]) {
  test(candidate ? 'working-tree v2 FastAPI rules with the pinned v2 Python runtime'
                 : 'published FastAPI example with the pinned Python runtime', t => {
    const scratch = mkdtempSync(join(tmpdir(), 'fastapi-compat-'));
    t.after(() => rmSync(scratch, { recursive: true, force: true }));
    const project = join(scratch, 'project');
    cpSync(example, project, { recursive: true });
    const settings = join(project, 'lekalo.yaml');
    let config = readFileSync(settings, 'utf8');
    assert(config.includes(releaseRules));
    if (candidate) {
      assert.match(candidateRuntime, /^gh\/ichinya\/lekalo-python#[0-9a-f]{40}$/);
      config = config.replace(releaseRules, JSON.stringify('path:' + rulesRoot))
                     .replace(oldRuntime, candidateRuntime);
      writeFileSync(settings, config);
    }
    const env = { ...process.env, LEKALO_PACKAGE_HOME: join(scratch, 'cache') };
    delete env.LEKALO_PROJECT;
    delete env.LEKALO_SERVICES;
    function run(args, exit = 0) {
      const result = spawnSync(process.env.LEKALO_BIN || 'lekalo', ['--json', 'runtime', ...args], {
        cwd: project, encoding: 'utf8', timeout: 120_000,
        env,
      });
      assert.ifError(result.error);
      assert.equal(result.status, exit, result.stderr || result.stdout);
      return JSON.parse(exit === 0 ? result.stdout : result.stderr);
    }
    const locked = run(['lock']).lock.components.api;
    assert.equal(locked.runtime.package.revision, (candidate ? candidateRuntime : oldRuntime).split('#')[1]);
    assert.equal(locked.runtime.package.manifest.version, candidate ? '0.3.3' : '0.2.0');
    if (candidate) assert.equal(locked.rules[0].manifest.version, '0.3.0');
    if (!candidate) {
      assert.equal(locked.rules[0].revision, releaseRules.split('#')[1]);
      assert.equal(locked.rules[0].manifest.version, '0.2.0');
    }
    run(['lock', '--offline']);
    const check = ['check', '--component', 'api'];
    run(check);
    const exportRule = ['export', '--component', 'api', '--package', 'lekalo-python-fastapi', '--rule', 'health-route'];
    const { contract } = run(exportRule);
    assert.equal(contract.rule, 'health-route');
    assert.equal(contract.package, 'lekalo-python-fastapi');
    assert.deepEqual(contract.fact.routes, [{ method: 'GET', path: '/health' }]);

    const source = join(project, 'app', 'main.py');
    const original = readFileSync(source, 'utf8');
    if (candidate) {
      const lockPath = join(project, 'lekalo.runtime.lock');
      const pins = readFileSync(lockPath);
      for (const path of ['health', '//health', '/health/']) {
        writeFileSync(source, original.replace('/health', path));
        for (const operation of [check, exportRule]) {
          const refusal = run(operation, 1);
          assert.equal(refusal.diagnostics[0].id, 'runtime.rule-failed', path);
          assert.equal(refusal.diagnostics[0].data.rule, 'health-route', path);
          assert.equal(refusal.contract, undefined, path);
        }
        assert.deepEqual(readFileSync(lockPath), pins);
      }
    }
    writeFileSync(source, original.replace('/health', '/ready'));
    const [violation] = run(check, 1).diagnostics;
    assert.equal(violation.id, 'runtime.rule-failed');
    assert.equal(violation.data.rule, 'health-route');

    if (candidate) {
      // The old release remains valid for old rules, but must refuse the new
      // binding rather than quietly ignore the descriptor's v2 fields.
      const lockFile = join(project, 'lekalo.runtime.lock');
      const before = readFileSync(lockFile);
      writeFileSync(settings, config.replace(candidateRuntime, oldRuntime));
      assert.equal(run(['lock'], 5).diagnostics[0].data.detail, 'rules-runtime-incompatible');
      assert.deepEqual(readFileSync(lockFile), before);
      writeFileSync(settings, config);
    }

    const stub = join(scratch, 'declarations-only.mjs');
    writeFileSync(stub, `import { readFileSync } from 'node:fs';
const { protocol, request_id } = JSON.parse(readFileSync(0, 'utf8'));
const result = { id: 'declarations-only', version: '1.0.0', rules_api: ['lekalo/contract-rules/v1'],
  capabilities: ['source.declarations/v1'], operations: ['check'] };
process.stdout.write(JSON.stringify({ protocol, request_id, result }));`);
    const lockFile = join(project, 'lekalo.runtime.lock');
    const before = readFileSync(lockFile);
    writeFileSync(settings, config.replace(/^    target_version: .*\n/m, '').replace(/^    runtime: .*$/m,
      ['    runtime:', '      command:', ...[process.execPath, stub].map(s => '        - ' + JSON.stringify(s))].join('\n')));
    assert.equal(run(['lock'], 5).diagnostics[0].data.detail, 'rules-capability-missing');
    assert.deepEqual(readFileSync(lockFile), before);
  });
}
