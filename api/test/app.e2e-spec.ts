/**
 * End-to-end tests of the public API: the real Mizan engine (Python) behind this Nest app, with Claude played by
 * the engine's local stand-in (tests/mock_api.py). Never contacts Anthropic, costs nothing.
 *
 *   npm run test:e2e        (PYTHON=... to choose the Python; MIZAN_ENGINE_DIR=... the engine folder)
 *
 * Node's own test runner (node:test) on the compiled tests: Nest 12 is ESM-only, which Jest can load only on
 * Node 24.9+; this runs on Node 22.12+ and 24.
 */
import './setup-env';
import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { ChildProcess, spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { Test } from '@nestjs/testing';
import { ConfigModule } from '@nestjs/config';
import type { NestExpressApplication } from '@nestjs/platform-express';
import request from 'supertest';
import { AppModule } from '../src/app.module';
import { MizanEngineClient, MizanModule } from '../src/mizan';
import { configureApp } from '../src/setup';

const KEY = 'public-test-key';
const ENGINE_KEY = 'engine-test-key';
const CAR = 'اشتريت سيارة مستعملة من معرض قبل أسبوعين وظهر فيها عيب في القير والمعرض رفض يرجعها';
const UNCOVERED = 'عندي خلاف مع جهة على مبلغ ولا أعرف ماذا أفعل';

// run from this folder (npm run test:e2e): the engine is ../engine in the package, .. in the source tree
const engineDir = [process.env.MIZAN_ENGINE_DIR, resolve(process.cwd(), '../engine'), resolve(process.cwd(), '..')]
  .filter((d): d is string => !!d)
  .find((d) => existsSync(join(d, 'server.py')));
const python = process.env.PYTHON ?? 'python';
const tmp = mkdtempSync(join(tmpdir(), 'mizan-nest-e2e-'));
const mockLog = join(tmp, 'claude_requests.jsonl');

let mock: ChildProcess;
let engine: ChildProcess;
let engineUrl: string;
let app: NestExpressApplication;

function freePort(): Promise<number> {
  return new Promise((ok, fail) => {
    const s = createServer();
    s.listen(0, '127.0.0.1', () => {
      const port = (s.address() as { port: number }).port;
      s.close(() => ok(port));
    });
    s.on('error', fail);
  });
}

async function waitFor(url: string, ms = 90000): Promise<void> {
  const until = Date.now() + ms;
  while (Date.now() < until) {
    try {
      if ((await fetch(url)).ok) return;
    } catch {
      // not up yet
    }
    await new Promise((r) => setTimeout(r, 300));
  }
  throw new Error(`not up: ${url}`);
}

function cleanEnv(extra: Record<string, string>): NodeJS.ProcessEnv {
  const env: NodeJS.ProcessEnv = {};
  for (const [k, v] of Object.entries(process.env)) {
    if (!k.startsWith('ANTHROPIC_') && !k.startsWith('MIZAN_') && !k.startsWith('MOCK_')) env[k] = v;
  }
  return { ...env, PYTHONIOENCODING: 'utf-8', ...extra };
}

const claudeCalls = () => (existsSync(mockLog) ? readFileSync(mockLog, 'utf8').split('\n').filter(Boolean).length : 0);

/** A request with the key and a user id. */
function api(method: 'get' | 'post', path: string, user = 'u1') {
  return request(app.getHttpServer())[method](path).set('Authorization', `Bearer ${KEY}`).set('X-User-Id', user);
}

/** Each key of `partial` equals the same key of `actual`. */
function matches(actual: any, partial: Record<string, unknown>): void {
  for (const [k, v] of Object.entries(partial)) assert.deepEqual(actual?.[k], v, `${k}: ${JSON.stringify(actual?.[k])}`);
}

/** The server-sent events of a streamed response. */
function sse(text: string): { event: string; data: any }[] {
  return text
    .split('\n\n')
    .filter((b) => b.trim())
    .map((block) => {
      const event = /^event: (.*)$/m.exec(block)?.[1] ?? 'message';
      const data = /^data: (.*)$/m.exec(block)?.[1];
      return { event, data: data ? JSON.parse(data) : null };
    });
}

const raw = (res: any, cb: (err: Error | null, body: string) => void) => {
  let body = '';
  res.setEncoding('utf8');
  res.on('data', (c: string) => (body += c));
  res.on('end', () => cb(null, body));
};

before(async () => {
  if (!engineDir) throw new Error('engine folder not found (set MIZAN_ENGINE_DIR)');
  const mockPort = await freePort();
  mock = spawn(python, ['-X', 'utf8', join(engineDir, 'tests', 'mock_api.py'), String(mockPort)], {
    env: cleanEnv({ MOCK_LOG: mockLog }),
    stdio: 'ignore',
  });
  const enginePort = await freePort();
  engineUrl = `http://127.0.0.1:${enginePort}`;
  engine = spawn(python, ['-X', 'utf8', join(engineDir, 'server.py'), '--port', String(enginePort)], {
    env: cleanEnv({
      MIZAN_ENV_FILE: '',
      ANTHROPIC_API_KEY: 'test-not-a-key',
      ANTHROPIC_BASE_URL: `http://127.0.0.1:${mockPort}`,
      MIZAN_API_KEYS: ENGINE_KEY,
      MIZAN_USAGE_LOG: join(tmp, 'usage.jsonl'),
      MIZAN_VISITS_FILE: join(tmp, 'visits.json'),
    }),
    stdio: 'ignore',
  });
  await waitFor(`${engineUrl}/v1/health`);

  Object.assign(process.env, {
    API_KEYS: KEY,
    MIZAN_ENGINE_URL: engineUrl,
    MIZAN_ENGINE_KEY: ENGINE_KEY,
    REQUIRE_USER_ID: '1',
    CORS_ORIGINS: 'https://app.example',
    LOG_REQUESTS: '0',
  });
  const moduleRef = await Test.createTestingModule({ imports: [AppModule] }).compile();
  app = moduleRef.createNestApplication<NestExpressApplication>({ logger: ['error'] });
  configureApp(app, { logRequests: false });
  await app.init();
}, { timeout: 120000 });

after(async () => {
  await app?.close();
  engine?.kill();
  mock?.kill();
});

describe('access', () => {
  it('health needs no key and reports the engines', async () => {
    const res = await request(app.getHttpServer()).get('/v1/health').expect(200);
    assert.equal(res.body.ok, true);
    assert.equal(res.body.engine.engines.claude.available, true);
    assert.ok(res.body.engine.library.judgments > 0);
  });

  it('refuses a missing or wrong key, accepts Bearer and X-Api-Key', async () => {
    const res = await request(app.getHttpServer()).get('/v1/laws').set('X-User-Id', 'u1').expect(401);
    assert.equal(res.body.error.code, 'unauthorized');
    await request(app.getHttpServer()).get('/v1/laws').set('X-User-Id', 'u1').set('Authorization', 'Bearer wrong').expect(401);
    await request(app.getHttpServer()).get('/v1/laws').set('X-User-Id', 'u1').set('X-Api-Key', KEY).expect(200);
  });

  it('needs X-User-Id, at most 128 characters', async () => {
    const missing = await request(app.getHttpServer()).get('/v1/laws').set('Authorization', `Bearer ${KEY}`).expect(400);
    assert.equal(missing.body.error.code, 'missing_user');
    const long = await api('get', '/v1/laws', 'x'.repeat(129)).expect(400);
    assert.equal(long.body.error.code, 'invalid_user');
  });

  it("keeps each user's consultations to that user", async () => {
    const { body } = await api('post', '/v1/consultations').send({ description: CAR }).expect(200);
    const other = await api('get', `/v1/consultations/${body.id}`, 'someone-else').expect(404);
    assert.equal(other.body.error.code, 'not_found');
  });

  it('allows the configured browser origin only', async () => {
    const ok = await request(app.getHttpServer())
      .options('/v1/consultations')
      .set('Origin', 'https://app.example')
      .set('Access-Control-Request-Method', 'POST');
    assert.equal(ok.headers['access-control-allow-origin'], 'https://app.example');
    const other = await request(app.getHttpServer()).get('/v1/health').set('Origin', 'https://evil.example');
    assert.equal(other.headers['access-control-allow-origin'], undefined);
  });
});

describe('the switcher', () => {
  it('lists mizan, auto and claude with Arabic names', async () => {
    const { body } = await api('get', '/v1/engines').expect(200);
    assert.equal(body.default, 'mizan');
    assert.deepEqual(body.engines.map((e: any) => e.id), ['mizan', 'auto', 'claude']);
    for (const e of body.engines) {
      assert.ok(e.name);
      assert.equal(e.available, true);
    }
    assert.ok(body.engines[2].remaining_today > 0);
  });

  it("mizan: the bank's questions, the answers, then Mizan's paper", async () => {
    const start = await api('post', '/v1/consultations').send({ description: CAR, engine: 'mizan' }).expect(200);
    assert.equal(start.body.status, 'questions');
    assert.equal(start.body.question_source, 'bank');
    assert.ok(start.body.questions.length > 2);
    const id = start.body.id;
    const answers = start.body.questions.map((q: any) => q.options[0] ?? '');
    const done = await api('post', `/v1/consultations/${id}/answers`).send({ answers, city: 'جدة' }).expect(200);
    const paper = done.body.papers.at(-1);
    assert.equal(done.body.status, 'answered');
    assert.equal(paper.engine, 'mizan');
    matches(paper.routing, { mode: 'mizan', chosen: 'mizan', reason: 'requested' });
    assert.ok(paper.html.includes('class="paper"'));
    assert.ok(paper.sources.articles.length > 0);
    assert.equal(paper.cost_usd, 0);
    assert.equal(done.body.upgrade_available, true);

    const page = await api('get', `/v1/consultations/${id}/paper.html`).expect(200);
    assert.ok(page.headers['content-type'].includes('text/html'));
    assert.ok(page.text.includes('dir="rtl"'));

    const follow = await api('post', `/v1/consultations/${id}/messages`).send({ text: 'هل يحق لي طلب تعويض؟' }).expect(200);
    assert.equal(follow.body.papers.length, 2);
    assert.equal(follow.body.papers[1].purpose, 'follow_up');
  });

  it("auto: a case the library covers stays with Mizan's engine and never calls Claude", async () => {
    const before = claudeCalls();
    const start = await api('post', '/v1/consultations').send({ description: CAR, engine: 'auto' }).expect(200);
    const done = await api('post', `/v1/consultations/${start.body.id}/answers`).send({ skip: true }).expect(200);
    const paper = done.body.papers.at(-1);
    assert.equal(paper.engine, 'mizan');
    matches(paper.routing, { mode: 'auto', chosen: 'mizan', reason: 'covered', missing: [] });
    assert.ok(paper.routing.signals.judgments >= 2);
    assert.equal(claudeCalls(), before);
  });

  it("auto: a case the library does not cover goes to Claude, streamed through the API", async () => {
    const start = await api('post', '/v1/consultations').send({ description: UNCOVERED, engine: 'auto' }).expect(200);
    assert.equal(start.body.question_source, 'claude');
    const res = await api('post', `/v1/consultations/${start.body.id}/answers?stream=1`)
      .send({ answers: ['نعم', 'قبل شهر'] })
      .buffer(true)
      .parse(raw)
      .expect(200);
    assert.ok(res.headers['content-type'].includes('text/event-stream'));
    const events = sse(res.body);
    const writing = events.find((e) => e.event === 'progress' && e.data.stage === 'writing');
    assert.equal(writing?.data.engine, 'claude');
    assert.equal(events.some((e) => e.event === 'partial'), true);
    const done = events.at(-1)!;
    assert.equal(done.event, 'done');
    const paper = done.data.papers.at(-1);
    assert.equal(paper.engine, 'claude');
    assert.equal(paper.routing.reason, 'not_covered');
    assert.ok(paper.routing.missing.includes('no_topic'));
  });

  it('claude: asked for directly', async () => {
    const start = await api('post', '/v1/consultations').send({ description: CAR, engine: 'claude' }).expect(200);
    const done = await api('post', `/v1/consultations/${start.body.id}/answers`).send({ skip: true }).expect(200);
    matches(done.body.papers.at(-1), { engine: 'claude', kind: 'claude' });
    assert.equal(done.body.papers.at(-1).routing.reason, 'requested');
  });

  it("switching engine mid-consultation, and upgrading Mizan's paper to Claude's", async () => {
    const start = await api('post', '/v1/consultations').send({ description: CAR }).expect(200);
    const id = start.body.id;
    const done = await api('post', `/v1/consultations/${id}/answers`).send({ skip: true, engine: 'claude' }).expect(200);
    assert.equal(done.body.engine, 'mizan');
    assert.equal(done.body.papers.at(-1).engine, 'claude');

    const second = await api('post', '/v1/consultations').send({ description: CAR, engine: 'mizan' }).expect(200);
    await api('post', `/v1/consultations/${second.body.id}/answers`).send({ skip: true }).expect(200);
    const upgraded = await api('post', `/v1/consultations/${second.body.id}/upgrade`).expect(200);
    matches(upgraded.body.papers.at(-1), { engine: 'claude', purpose: 'upgrade' });
    const again = await api('post', `/v1/consultations/${second.body.id}/upgrade`).expect(409);
    assert.equal(again.body.error.code, 'nothing_to_upgrade');
  });

  it('the client, used from a backend: streamed events parsed', async () => {
    const mizan = app.get(MizanEngineClient);
    const start = await mizan.createConsultation('backend-user', { description: CAR, engine: 'auto' });
    const names: string[] = [];
    let last: any;
    for await (const e of MizanEngineClient.events(await mizan.answerStream('backend-user', start.id, { skip: true }))) {
      names.push(e.event);
      last = e;
    }
    assert.equal(names[0], 'progress');
    assert.equal(last.event, 'done');
    assert.equal(last.data.papers.at(-1).routing.reason, 'covered');
  });
});

describe('validation and errors', () => {
  it('an unknown engine', async () => {
    const res = await api('post', '/v1/consultations').send({ description: CAR, engine: 'gpt' }).expect(400);
    assert.equal(res.body.error.code, 'invalid_request');
    assert.ok(res.body.error.details.join(' ').includes('engine'));
  });

  it('a missing or too long description', async () => {
    await api('post', '/v1/consultations').send({}).expect(400);
    await api('post', '/v1/consultations').send({ description: 'ب'.repeat(4001) }).expect(400);
  });

  it('answers that are not text, or to a question that does not exist', async () => {
    const { body } = await api('post', '/v1/consultations').send({ description: CAR }).expect(200);
    await api('post', `/v1/consultations/${body.id}/answers`).send({ answers: [123] }).expect(400);
    const res = await api('post', `/v1/consultations/${body.id}/answers`).send({ answers: { '29': 'x' } }).expect(400);
    assert.equal(res.body.error.code, 'invalid_answers');
  });

  it('unknown fields are dropped, not refused', async () => {
    await api('post', '/v1/consultations').send({ description: CAR, extra_field: 1 }).expect(200);
  });

  it('a body over 64 KB, and malformed JSON', async () => {
    const big = await api('post', '/v1/consultations').send({ description: 'ا'.repeat(70000) }).expect(413);
    assert.equal(big.body.error.code, 'too_large');
    const bad = await api('post', '/v1/consultations').set('Content-Type', 'application/json').send('{bad').expect(400);
    assert.equal(bad.body.error.code, 'invalid_json');
  });

  it('unknown consultations and routes', async () => {
    assert.equal((await api('get', '/v1/consultations/not-an-id').expect(404)).body.error.code, 'not_found');
    assert.equal((await api('get', '/v1/consultations/c_0000000000').expect(404)).body.error.code, 'not_found');
    assert.equal((await api('get', '/v1/nothing').expect(404)).body.error.code, 'not_found');
  });

  it('a streamed call that fails ends with an error event', async () => {
    const { body } = await api('post', '/v1/consultations').send({ description: CAR }).expect(200);
    const res = await api('post', `/v1/consultations/${body.id}/upgrade`)
      .set('Accept', 'text/event-stream')
      .buffer(true)
      .parse(raw)
      .expect(200);
    const last = sse(res.body).at(-1)!;
    assert.equal(last.event, 'error');
    assert.equal(last.data.error.code, 'nothing_to_upgrade');
  });
});

describe('library', () => {
  it('search, laws, lawyers and the stylesheet', async () => {
    const found = await api('get', '/v1/search').query({ q: 'عيب خفي في سيارة', k: 3 }).expect(200);
    assert.ok(found.body.judgments.length > 0);
    assert.ok(found.body.articles.length > 0);
    await api('get', '/v1/search').query({ q: 'x', k: 99 }).expect(400);
    const laws = await api('get', '/v1/laws').expect(200);
    assert.ok(laws.body.laws.length > 3);
    const lawyers = await api('get', '/v1/lawyers').query({ area: 'civil', city: 'جدة' }).expect(200);
    assert.equal(Array.isArray(lawyers.body.lawyers), true);
    await api('get', '/v1/lawyers').query({ area: 'space' }).expect(400);
    const css = await request(app.getHttpServer()).get('/v1/paper.css').expect(200);
    assert.ok(css.headers['content-type'].includes('text/css'));
  });

  it('serves its documentation', async () => {
    await request(app.getHttpServer()).get('/docs').expect(200);
    const spec = await request(app.getHttpServer()).get('/openapi.json').expect(200);
    for (const path of ['/v1/consultations', '/v1/consultations/{id}/answers', '/v1/engines', '/v1/health']) assert.ok(path in spec.body.paths, path);
    assert.ok(spec.body.components.schemas.Routing.properties.reason.enum.includes('not_covered'));
  });
});

describe('engine problems', () => {
  async function appWith(options: Record<string, unknown>) {
    const moduleRef = await Test.createTestingModule({
      imports: [ConfigModule.forRoot({ ignoreEnvFile: true }), MizanModule.forRoot({ apiKeys: [], requireUserId: false, ...options })],
    }).compile();
    const other = moduleRef.createNestApplication<NestExpressApplication>({ logger: false });
    configureApp(other, { logRequests: false });
    await other.init();
    return other;
  }

  it('engine down: 503 engine_unavailable, and health says so', async () => {
    const other = await appWith({ engineUrl: 'http://127.0.0.1:9', engineKey: ENGINE_KEY });
    try {
      const res = await request(other.getHttpServer()).get('/v1/laws').expect(503);
      assert.equal(res.body.error.code, 'engine_unavailable');
      const health = await request(other.getHttpServer()).get('/v1/health').expect(503);
      assert.equal(health.body.ok, false);
    } finally {
      await other.close();
    }
  });

  it("the engine refuses this API's key: 502, not the caller's 401", async () => {
    const other = await appWith({ engineUrl, engineKey: 'wrong' });
    try {
      const res = await request(other.getHttpServer()).get('/v1/laws').expect(502);
      assert.equal(res.body.error.code, 'engine_auth_failed');
    } finally {
      await other.close();
    }
  });

  it('routes: false gives the client only, for your own controllers', async () => {
    const other = await appWith({ engineUrl, engineKey: ENGINE_KEY, routes: false });
    try {
      await request(other.getHttpServer()).get('/v1/laws').expect(404);
      const laws = await other.get(MizanEngineClient).laws('u1');
      assert.ok(laws.laws.length > 3);
    } finally {
      await other.close();
    }
  });
});
