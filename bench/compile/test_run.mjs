// runJS without a browser: a stubbed fetch records what runProgram sends.
//   node bench/compile/test_run.mjs
import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';

const source = readFileSync(new URL('../../Sources/CompileRunJS.swift', import.meta.url), 'utf8');
const runJS = source.match(/let runJS = #"""\n([\s\S]*?)\n"""#/)[1];
// The option lookup parses a select from the step's answer; only querySelector is needed.
const DOMParser = class {
  parseFromString(text) {
    const opts = [...(text.match(/<option\b[^>]*>[\s\S]*?<\/option>/gi) || [])].map(m => {
      const open = m.indexOf('>');
      const name = /\bvalue\s*=\s*"([^"]*)"/i.exec(m.slice(0, open));
      return { value: name ? name[1] : '', text: m.slice(open + 1, -9).trim() };
    });
    return {
      querySelector: () => ({
        value: '',
        querySelectorAll: () => opts.map(o => ({ value: o.value, textContent: o.text })),
      }),
      querySelectorAll: () => [],
    };
  }
};
const runProgram = new Function('DOMParser', runJS + '\nreturn runProgram;')(DOMParser);

const sent = [];
globalThis.fetch = async (url, init) => {
  sent.push({ url, ...init });
  return { type: 'basic', status: 200, headers: new Headers(), text: async () => '{"ok": true}' };
};

const step = body => ({ program: { origin: 'http://127.0.0.1:1', params: [{ name: 'who', type: 'string' }], steps: [
  { id: 'w', kind: 'write', method: 'POST', url: { path: ['api', 'move'], query: [] }, headers: [], body: { type: 'json', value: body } }] } });

const PAGE = `<html><select name="product"><option value="p8f3k2">USB-C cable</option><option value="k11d9s">HDMI cable</option></select></html>`;
const optionStep = (param, params) => ({ origin: 'http://127.0.0.1:1', params,
  steps: [
    { id: 'r', kind: 'source', method: 'GET', url: { path: ['shop', 'new'], query: [] }, headers: [], body: null },
    { id: 'w', kind: 'write', method: 'POST', url: { path: ['api', 'order'], query: [] }, headers: [],
      body: { type: 'json', value: { product_id: param } } }] });
const PARAM = { name: 'product', type: 'string' };
const optionRun = async (value, commit = true, page = PAGE) => {
  sent.length = 0;
  globalThis.fetch = async (url, init) => {
    sent.push({ url, ...init });
    return { type: 'basic', status: 200, headers: new Headers(),
      text: async () => url.endsWith('/shop/new') ? page : '{"ok": true}' };
  };
  return runProgram(optionStep({ param: 'product', option: { from: 'r', select: 'product' } }, [PARAM]), { product: value }, commit);
};
const tests = {
  'a param with an option sends the option value of the label': async () => {
    const out = await optionRun('USB-C cable');
    assert.equal(out.ok, true, out.error);
    assert.deepEqual(JSON.parse(sent.at(-1).body), { product_id: 'p8f3k2' });
  },
  'a param with an option passes a value already equal to the option value': async () => {
    const out = await optionRun('k11d9s');
    assert.equal(out.ok, true, out.error);
    assert.deepEqual(JSON.parse(sent.at(-1).body), { product_id: 'k11d9s' });
  },
  'an option param fails before the write for a label no option has': async () => {
    sent.length = 0;
    const out = await optionRun('Fibre cable');
    assert.equal(out.ok, false);
    assert.match(out.error, /no option labelled Fibre cable in select name=product/, out.error);
    assert.deepEqual(sent.map(s => s.url), ['http://127.0.0.1:1/shop/new']);
  },
  'a select whose options the page script builds sends the value as given': async () => {
    const out = await optionRun('retro', true, '<html><select name="product"></select></html>');
    assert.equal(out.ok, true, out.error);
    assert.deepEqual(JSON.parse(sent.at(-1).body), { product_id: 'retro' });
  },
  'an option param also fails a dry run for a label no option has': async () => {
    const out = await optionRun('Fibre cable', false);
    assert.equal(out.ok, false);
    assert.match(out.error, /no option labelled Fibre cable in select name=product/, out.error);
  },
  'a prefix is put back in front of a resolved from value': async () => {
    const program = { origin: 'http://127.0.0.1:1', params: [], steps: [
      { id: 'r', kind: 'source', method: 'POST', url: { path: ['api', 'token'], query: [] }, headers: [],
        body: { type: 'json', value: {} } },
      { id: 'w', kind: 'write', method: 'POST', url: { path: ['api', 'order'], query: [] },
        headers: [['Authorization', { from: 'r', json: ['access_token'], prefix: 'Bearer ' }]], body: { type: 'json', value: {} } }] };
    globalThis.fetch = async (url, init) => {
      sent.push({ url, ...init });
      return { type: 'basic', status: 200, headers: new Headers(), text: async () => '{"access_token":"tk_1"}' };
    };
    const out = await runProgram(program, {}, true);
    assert.equal(out.ok, true, out.error);
    assert.equal(sent.at(-1).headers.Authorization, 'Bearer tk_1');
  },
  'a body key named from or const is data, not a binding': async () => {
    const { program } = step({ from: { param: 'who' }, to: { const: 'bob' }, const: { const: 3 }, note: { cookie: { const: 'x' } } });
    const out = await runProgram(program, { who: 'alice' }, true);
    assert.equal(out.ok, true, out.error);
    assert.deepEqual(JSON.parse(sent.at(-1).body), { from: 'alice', to: 'bob', const: 3, note: { cookie: 'x' } });
  },
  'a from-header binding resolves from the earlier step\'s response header': async () => {
    sent.length = 0;
    const program = { origin: 'http://127.0.0.1:1', params: [], steps: [
      { id: 'r', kind: 'source', method: 'GET', url: { path: ['api', 'doc'], query: [] }, headers: [], body: null },
      { id: 'w', kind: 'write', method: 'POST', url: { path: ['api', 'doc'], query: [] },
        headers: [['If-Match', { from: 'r', header: 'etag' }]], body: null }] };
    globalThis.fetch = async (url, init) => {
      sent.push({ url, ...init });
      return { type: 'basic', status: 200, headers: new Headers({ ETag: '"w_3c8d1e7a9f2b"' }), text: async () => 'ok' };
    };
    const out = await runProgram(program, {}, true);
    assert.equal(out.ok, true, out.error);
    assert.equal(sent.at(-1).headers['If-Match'], '"w_3c8d1e7a9f2b"');
  },
  'a missing response header fails the run': async () => {
    sent.length = 0;
    const program = { origin: 'http://127.0.0.1:1', params: [], steps: [
      { id: 'r', kind: 'source', method: 'GET', url: { path: ['api', 'doc'], query: [] }, headers: [], body: null },
      { id: 'w', kind: 'write', method: 'POST', url: { path: ['api', 'doc'], query: [] },
        headers: [['If-Match', { from: 'r', header: 'etag' }]], body: null }] };
    globalThis.fetch = async (url, init) => {
      sent.push({ url, ...init });
      return { type: 'basic', status: 200, headers: new Headers(), text: async () => 'ok' };
    };
    const out = await runProgram(program, {}, true);
    assert.equal(out.ok, false);
    assert.match(out.error, /no etag response header/, out.error);
  },
  'a dry run sends nothing and shows each bound field of a JSON body': async () => {
    sent.length = 0;
    globalThis.fetch = async (url, init) => { sent.push({ url, ...init }); return { type: 'basic', status: 200, headers: new Headers(), text: async () => '{"ok": true}' }; };
    const { program } = step({ from: { param: 'who' }, deep: [{ const: 1 }, { uuid: true }] });
    const out = await runProgram(program, { who: 'alice' }, false);
    assert.equal(sent.length, 0);
    assert.deepEqual(out.steps[0].fields, { 'body.from': 'param who = alice', 'body.deep.0': 'const', 'body.deep.1': 'uuid' });
  },
  'a multipart body is sent as FormData with no Content-Type header': async () => {
    const program = { origin: 'http://127.0.0.1:1', params: [{ name: 'who', type: 'string' }], steps: [
      { id: 'w', kind: 'write', method: 'POST', url: { path: ['api', 'upload'], query: [] }, headers: [],
        body: { type: 'form', multipart: true, pairs: [['who', { param: 'who' }], ['n', { const: 1 }]] } }] };
    const out = await runProgram(program, { who: 'alice' }, true);
    assert.equal(out.ok, true, out.error);
    assert.ok(sent.at(-1).body instanceof FormData, 'body is not a FormData');
    assert.equal(sent.at(-1).body.get('who'), 'alice');
    assert.equal(sent.at(-1).body.get('n'), '1');
    assert.ok(Object.keys(sent.at(-1).headers).every(h => h.toLowerCase() !== 'content-type'), 'Content-Type was set by hand');
  },
  'a plain form body is still urlencoded': async () => {
    sent.length = 0;
    const program = { origin: 'http://127.0.0.1:1', params: [{ name: 'who', type: 'string' }], steps: [
      { id: 'w', kind: 'write', method: 'POST', url: { path: ['api', 'move'], query: [] }, headers: [],
        body: { type: 'form', pairs: [['who', { param: 'who' }]] } }] };
    const out = await runProgram(program, { who: 'alice' }, true);
    assert.equal(out.ok, true, out.error);
    assert.equal(sent.at(-1).body, 'who=alice');
    assert.equal(sent.at(-1).headers['Content-Type'], 'application/x-www-form-urlencoded');
  },
  'a follow step is fetched with redirect follow and its answer is the final page': async () => {
    sent.length = 0;
    const program = { origin: 'http://127.0.0.1:1', params: [], steps: [
      { id: 'f', kind: 'write', method: 'POST', follow: true, url: { path: ['k2', 'connect'], query: [] }, headers: [],
        body: { type: 'form', pairs: [['service', 'k2']] }, expect: { status: [300, 399] } },
      { id: 'w', kind: 'write', method: 'POST', url: { path: ['k2', 'authorize'], query: [] }, headers: [],
        body: { type: 'form', pairs: [['state', { from: 'f', around: { before: 'value="', after: '"' } }]] }, expect: { status: [200, 299] } }] };
    globalThis.fetch = async (url, init) => {
      sent.push({ url, ...init });
      // A followed redirect answers with the page it lands on.
      return url.endsWith('/k2/connect') && init.redirect === 'follow'
        ? { type: 'basic', status: 200, headers: new Headers(), text: async () => '<html><input name="state" value="st_9f8e7d6c5b4a"></html>' }
        : url.endsWith('/k2/connect')
          ? { type: 'opaqueredirect', status: 0, headers: new Headers(), text: async () => '' }
          : { type: 'basic', status: 200, headers: new Headers(), text: async () => '<html>connected</html>' };
    };
    const out = await runProgram(program, {}, true);
    assert.equal(out.ok, true, out.error);
    assert.equal(sent[0].redirect, 'follow');
    assert.equal(sent[1].redirect, 'manual');
    assert.equal(sent[1].body, 'state=st_9f8e7d6c5b4a');
  },
  'a step with a page is fetched with the origin plus that page as its referrer': async () => {
    sent.length = 0;
    const program = { origin: 'http://127.0.0.1:1', params: [], steps: [
      { id: 'w', kind: 'write', method: 'POST', page: '/z2/compose', url: { path: ['api', 'send'], query: [] }, headers: [],
        body: { type: 'json', value: { note: { const: 'x' } } } }] };
    const out = await runProgram(program, {}, true);
    assert.equal(out.ok, true, out.error);
    assert.equal(sent[0].referrer, 'http://127.0.0.1:1/z2/compose');
  },
  'a step without a page is sent as now, without a referrer': async () => {
    sent.length = 0;
    const { program } = step({ note: { const: 'x' } });
    const out = await runProgram(program, {}, true);
    assert.equal(out.ok, true, out.error);
    assert.ok(!('referrer' in sent[0]), 'a referrer was set for a step without a page');
  },
  'a text body is sent as the page wrote it, and one that held JSON as JSON': async () => {
    for (const [value, want] of [[{ const: 'item=lamp&qty=red' }, 'item=lamp&qty=red'], [{ param: 'who' }, 'alice'],
      [{ to: { param: 'who' } }, '{"to":"alice"}'], [[{ param: 'who' }], '["alice"]']]) {
      const { program } = step(null);
      program.steps[0].body = { type: 'text', value };
      const out = await runProgram(program, { who: 'alice' }, true);
      assert.equal(out.ok, true, out.error);
      assert.equal(sent.at(-1).body, want);
    }
  },
  'a signature signs with a key resolved from an earlier step\'s answer': async () => {
    const { createHmac } = await import('node:crypto');
    sent.length = 0;
    const KEY = 'ak_1234567890abcdef';
    const program = { origin: 'http://127.0.0.1:1', params: [], steps: [
      { id: 'r', kind: 'source', method: 'GET', url: { path: ['api', 'key'], query: [] }, headers: [], body: null },
      { id: 'w', kind: 'write', method: 'POST', url: { path: ['api', 'pay'], query: [] },
        headers: [['X-Timestamp', { now: 's' }], ['X-Signature', { sign: {
          algorithm: 'HMAC-SHA-256', encoding: 'hex', key: { from: 'r', json: ['secret'] },
          data: [{ ref: 'header', name: 'X-Timestamp' }, { text: '.' }, { ref: 'body' }] } }]],
        body: { type: 'text', value: { const: '{"to":"bob"}' } } }] };
    globalThis.fetch = async (url, init) => {
      sent.push({ url, ...init });
      return { type: 'basic', status: 200, headers: new Headers(),
        text: async () => url.endsWith('/api/key') ? `{"secret":"${KEY}"}` : '{"ok": true}' };
    };
    const out = await runProgram(program, {}, true);
    assert.equal(out.ok, true, out.error);
    const last = sent.at(-1);
    const want = createHmac('sha256', KEY).update(last.headers['X-Timestamp'] + '.' + last.body).digest('hex');
    assert.equal(last.headers['X-Signature'], want, 'signature is not the HMAC of the rebuilt data under the answer key');
  },
  'a cookie binding with a prefix sends the scheme before the cookie value': async () => {
    sent.length = 0;
    globalThis.document = { cookie: 'other=1; token=eyJhbGciOiJIUzI1NiJ9.e30.sig' };
    globalThis.fetch = async (url, init) => {
      sent.push({ url, ...init });
      return { type: 'basic', status: 200, headers: new Headers(), text: async () => '{"ok": true}' };
    };
    const program = { origin: 'http://127.0.0.1:1', params: [], steps: [
      { id: 'w', kind: 'write', method: 'POST', url: { path: ['books'], query: [] },
        headers: [['Authorization', { prefix: 'Bearer ', cookie: 'token' }]], body: null }] };
    const out = await runProgram(program, {}, true);
    delete globalThis.document;
    assert.equal(out.ok, true, out.error);
    assert.equal(sent.at(-1).headers.Authorization, 'Bearer eyJhbGciOiJIUzI1NiJ9.e30.sig');
  },
  'a step on a sibling host goes to that host with the credentials mode recorded': async () => {
    sent.length = 0;
    const program = { origin: 'https://www.example.com', params: [{ name: 'who', type: 'string' }], steps: [
      { id: 'w', kind: 'write', method: 'POST', origin: 'https://api.example.com', credentials: 'same-origin',
        url: { path: ['signup'], query: [] }, headers: [], body: { type: 'json', value: { username: { param: 'who' } } } },
      { id: 'v', kind: 'write', method: 'POST', url: { path: ['note'], query: [] }, headers: [], body: null }] };
    const out = await runProgram(program, { who: 'ada' }, true);
    assert.equal(out.ok, true, out.error);
    assert.equal(sent[0].url, 'https://api.example.com/signup');
    assert.equal(sent[0].credentials, 'same-origin');
    assert.equal(sent[1].url, 'https://www.example.com/note');
    assert.equal(sent[1].credentials, 'include');
  },
  'a storage binding reads the item from the site\'s localStorage, and a missing one fails before the write': async () => {
    sent.length = 0;
    const items = { token: 'abc123token456' };
    globalThis.localStorage = { getItem: k => (k in items ? items[k] : null) };
    globalThis.fetch = async (url, init) => {
      sent.push({ url, ...init });
      return { type: 'basic', status: 200, headers: new Headers(), text: async () => '{"ok": true}' };
    };
    const program = { origin: 'http://127.0.0.1:1', params: [], steps: [
      { id: 'w', kind: 'write', method: 'POST', url: { path: ['notes'], query: [] },
        headers: [['x-auth-token', { storage: 'token' }], ['Authorization', { storage: 'token', prefix: 'Bearer ' }]], body: null }] };
    const out = await runProgram(program, {}, true);
    assert.equal(out.ok, true, out.error);
    assert.equal(sent.at(-1).headers['x-auth-token'], 'abc123token456');
    assert.equal(sent.at(-1).headers.Authorization, 'Bearer abc123token456');
    delete items.token;
    sent.length = 0;
    const gone = await runProgram(program, {}, true);
    delete globalThis.localStorage;
    assert.equal(gone.ok, false);
    assert.match(gone.error, /item token is missing/);
    assert.equal(gone.signedOut, true);
    assert.equal(sent.length, 0);
  },
  'a form post sends line breaks as CRLF, as a browser does': async () => {
    sent.length = 0;
    globalThis.fetch = async (url, init) => {
      sent.push({ url, ...init });
      return { type: 'basic', status: 200, headers: new Headers(), text: async () => 'ok' };
    };
    const program = { origin: 'http://127.0.0.1:1', params: [{ name: 'note', type: 'string' }], steps: [
      { id: 'w', kind: 'write', via: 'form', method: 'POST', url: { path: ['post'], query: [] }, headers: [],
        body: { type: 'form', pairs: [['comments', { param: 'note' }]] } }] };
    const out = await runProgram(program, { note: 'one\ntwo\r\nthree' }, true);
    assert.equal(out.ok, true, out.error);
    assert.equal(sent.at(-1).body, 'comments=one%0D%0Atwo%0D%0Athree');
  },
  'a form that lands elsewhere than recorded fails, and one landing on another id passes': async () => {
    const land = async (path, landing) => {
      sent.length = 0;
      globalThis.fetch = async (url, init) => {
        sent.push({ url, ...init });
        return { type: 'basic', status: 200, url: 'https://x.example' + path, headers: new Headers(), text: async () => '<p>hi</p>' };
      };
      return runProgram({ origin: 'https://x.example', params: [], steps: [
        { id: 'w', kind: 'write', via: 'form', follow: true, landing, method: 'POST', url: { path: ['authenticate'], query: [] },
          headers: [], body: { type: 'form', pairs: [['u', { const: 'tom' }]] } }] }, {}, true);
    };
    const away = await land('/login', '/secure');
    assert.equal(away.ok, false);
    assert.match(away.error, /landed on \/login, not \/secure/);
    assert.equal((await land('/secure', '/secure')).ok, true);
    assert.equal((await land('/orders/1043', '/orders/1042')).ok, true);
  },
  'a run stores what the page stored from an answer, and hides credential fields in what it returns': async () => {
    sent.length = 0;
    const jar = [];
    globalThis.document = { get cookie() { return ''; }, set cookie(v) { jar.push(v); } };
    const items = {};
    globalThis.localStorage = { setItem: (k, v) => { items[k] = v; }, getItem: k => items[k] ?? null };
    globalThis.fetch = async (url, init) => {
      sent.push({ url, ...init });
      return { type: 'basic', status: 200, headers: new Headers(),
        text: async () => '{"token": "eyJ.tok.en", "password": "pw-echoed", "author": "Ada", "userId": "u-1234567", "expires": "2026-12-19T18:54:43.000Z"}' };
    };
    const program = { origin: 'http://127.0.0.1:1', params: [], steps: [
      { id: 'w', kind: 'write', method: 'POST', url: { path: ['login'], query: [] }, headers: [], body: null,
        sets: [{ store: 'cookie', name: 'token', value: { from: 'w', json: ['token'] }, attrs: ['path=/'], maxAge: 60 },
               { store: 'cookie', name: 'expires', value: { from: 'w', json: ['expires'] }, encode: 'uri', attrs: [] },
               { store: 'storage', name: 'uid', value: { from: 'w', json: ['userId'] } }] }] };
    const out = await runProgram(program, {}, true);
    delete globalThis.document;
    delete globalThis.localStorage;
    assert.equal(out.ok, true, out.error);
    assert.deepEqual(jar, ['token=eyJ.tok.en; path=/; max-age=60', 'expires=2026-12-19T18%3A54%3A43.000Z']);
    assert.equal(items.uid, 'u-1234567');
    assert.deepEqual(out.result, { token: '(hidden)', password: '(hidden)', author: 'Ada', userId: '(hidden)', expires: '(hidden)' });
  },
};
let failed = 0;
for (const [name, test] of Object.entries(tests)) {
  try { await test(); console.log('ok  ', name); } catch (e) { failed++; console.log('FAIL', name, '\n', e.message); }
}
if (failed) process.exit(1);
console.log(`all ${Object.keys(tests).length} passed`);
