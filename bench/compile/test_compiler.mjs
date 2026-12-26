// Acceptance test for the compiler (compileProgram in Sources/CompileJS.swift), written before it.
// node bench/compile/test_compiler.mjs
//
// A capture is what a recorded tab saw, in time order:
//   {site, origin, events: [...]}, each event one of
//   {kind: 'request', id, via: 'fetch'|'xhr'|'form'|'document', method, url, headers: {name: value},
//    body: null | {type: 'json', value} | {type: 'form', pairs: [[name, value], ...]} | {type: 'text', value},
//    status, response: string|null, responseHeaders: {lowercased name: value}, t}
//   responseHeaders never holds set-cookie: a cookie value never leaves the page.
//   {kind: 'input', field, value, t}            a value an Umbra command typed, selected or checked
//     a <select> choice also carries label: the chosen option's trimmed text
//   {kind: 'crypto', op: 'importKey', key, bytes, t}  bytes: the key as text (UTF-8)
//   {kind: 'crypto', op: 'sign', key, algorithm, data, signature, t}  data as text, signature lowercase hex
//   {kind: 'script', url, text}
// A value the page read from a cookie arrives already replaced by {$cookie: NAME}: cookie values never
// leave the page.
//
// compileProgram(capture) returns {ok: true, program} or {ok: false, errors: [{step, field, reason}]}.
// program = {site, origin, params: [{name, type}], steps: [step]}
// step = {id, kind: 'source'|'write', via, method, url: {path: [part], query: [[name, binding]]},
//         headers: [[name, binding]], body: null | {type, value|pairs with bindings at the leaves},
//         expect: {status: [lo, hi], keys: [...]}}
//   path parts are strings or bindings; a write is any non-GET request; a source is a GET a later
//   step takes a value from. Steps keep capture order; GETs nothing depends on are dropped.
// binding = {param: NAME} | {param: NAME, option: {from: STEP_ID, select: NAME}} | {const: VALUE} | {cookie: NAME} | {now: 's'|'ms'} | {uuid: true}
//         | {from: STEP_ID, json: [path...]} | {from: STEP_ID, html: {tag: 'input'|'meta', name: NAME}}
//         | {from: STEP_ID, around: {before, after}} | {from: STEP_ID, header: NAME}  each may carry prefix: '<scheme> ' when the
//         value sent was '<scheme> <token>' and only the token has provenance
//         | {sign: {algorithm, encoding: 'hex', key: {script: URL_PATH, before, after}, data: [part]}}
//   sign data parts: {text: '...'} | {ref: 'method'} | {ref: 'path'} | {ref: 'body'} | {ref: 'header', name}
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';

const swift = readFileSync(fileURLToPath(new URL('../../Sources/CompileJS.swift', import.meta.url)), 'utf8');
const js = swift.match(/let compileJS = #"""\n([\s\S]*?)\n"""#/)[1];
const compileProgram = new Function(js + '\nreturn compileProgram;')();

const O = 'http://127.0.0.1:5555';
let clock = 1797060000000;
const t = () => (clock += 400);
const req = (id, method, path, extra = {}) => ({ kind: 'request', id, via: extra.via ?? (method === 'GET' ? 'fetch' : 'fetch'), method,
  url: O + path, headers: {}, body: null, status: 200, response: null, t: t(), ...extra });
const doc = (id, path, html) => req(id, 'GET', path, { via: 'document', response: html, headers: {} });
const input = (field, value) => ({ kind: 'input', field, value, t: t() });
const chosen = (field, value, label) => ({ kind: 'input', field, value, label, t: t() });
const json = v => ({ type: 'json', value: v });
const step = (program, method, pathEnd) => program.steps.find(s => s.method === method && s.url.path.join('/').endsWith(pathEnd));
const leaf = (body, key) => body.type === 'form' ? body.pairs.find(p => p[0] === key)[1] : body.value[key];
const header = (s, name) => s.headers.find(h => h[0].toLowerCase() === name.toLowerCase())?.[1];
const pathOf = s => s.url.path.map(p => typeof p === 'string' ? p : '{}').join('/');
const tests = [];
const test = (name, fn) => tests.push([name, fn]);
const compiled = capture => {
  const r = compileProgram(structuredClone(capture));
  assert.equal(r.ok, true, JSON.stringify(r.errors));
  return r.program;
};
// Secret values must never appear in a program: tokens, nonces, signatures, keys, typed values.
const clean = (program, ...secrets) => {
  const text = JSON.stringify(program);
  for (const s of secrets) assert.ok(!text.includes(String(s)), `program holds ${s}`);
};

const P1_TOKEN = 'tok_8f2a77c1d09e4b6a', P1_PAGE = `<html><head><title>Profile</title></head><body><form method="post" action="/p1/profile">
<input type="hidden" name="authenticity_token" value="${P1_TOKEN}"><label>Display name <input name="display_name"></label>
<button type="submit">Save</button></form></body></html>`;
const p1 = { site: 'shop', origin: O, events: [
  doc('r1', '/p1/profile', P1_PAGE),
  input('display_name', 'Jordan Lee'),
  req('r2', 'POST', '/p1/profile', { via: 'form', status: 303, body: { type: 'form', pairs: [['authenticity_token', P1_TOKEN], ['display_name', 'Jordan Lee']] } }),
] };
test('P1: a hidden-input token comes from the page, the typed name is a param', () => {
  const p = compiled(p1);
  const w = step(p, 'POST', 'p1/profile'), src = p.steps.find(s => s.kind === 'source');
  assert.equal(w.kind, 'write');
  assert.equal(w.via, 'form');
  assert.deepEqual(leaf(w.body, 'display_name'), { param: 'display_name' });
  assert.deepEqual(leaf(w.body, 'authenticity_token'), { from: src.id, html: { tag: 'input', name: 'authenticity_token' } });
  assert.equal(src.method, 'GET');
  assert.ok(pathOf(src).endsWith('p1/profile'));
  assert.deepEqual(p.params, [{ name: 'display_name', type: 'string' }]);
  assert.deepEqual(w.expect.status, [300, 399]);
  assert.ok(p.steps.indexOf(src) < p.steps.indexOf(w));
  clean(p, P1_TOKEN, 'Jordan Lee');
});

const p2 = { site: 'shop', origin: O, events: [
  doc('r1', '/p2/settings', '<html><select id="theme"><option>teal</option></select><button>Save</button></html>'),
  input('theme', 'teal'),
  req('r2', 'POST', '/api/p2/settings', { headers: { 'Content-Type': 'application/json', 'X-CSRF': { $cookie: 'csrf' } },
    body: json({ theme: 'teal' }), response: '{"ok":true}' }),
] };
test('P2: a header read from a cookie stays a cookie binding; unused GETs are dropped', () => {
  const p = compiled(p2);
  assert.equal(p.steps.length, 1);
  const w = p.steps[0];
  assert.deepEqual(header(w, 'X-CSRF'), { cookie: 'csrf' });
  assert.deepEqual(header(w, 'Content-Type'), { const: 'application/json' });
  assert.deepEqual(leaf(w.body, 'theme'), { param: 'theme' });
  assert.deepEqual(w.expect, { status: [200, 299], keys: ['ok'] });
});

const ID = 'p8f3k2';
const pSel = { site: 'shop', origin: O, events: [
  doc('r1', '/shop/new', `<html><select name="product"><option value="${ID}">USB-C cable</option><option value="k11d9s">HDMI cable</option></select></html>`),
  chosen('product', ID, 'USB-C cable'),
  req('r2', 'POST', '/api/shop/order', { headers: { 'Content-Type': 'application/json' }, body: json({ product_id: ID }), response: '{"ok":true}' }),
] };
test('a select that is not the first on its page still finds its options', () => {
  const p = compiled({ site: 'shop', origin: O, events: [
    doc('r1', '/shop/new', `<html><select name="colour"><option value="c1">Red</option></select><select name="product"><option value="${ID}">USB-C cable</option></select></html>`),
    chosen('product', ID, 'USB-C cable'),
    req('r2', 'POST', '/api/shop/order', { headers: { 'Content-Type': 'application/json' }, body: json({ product_id: ID }), response: '{"ok":true}' }),
  ] });
  assert.deepEqual(leaf(step(p, 'POST', 'shop/order').body, 'product_id'), { param: 'product', option: { from: 'r1', select: 'product' } });
});

test('P: a select choice sends the option value under the label as a param with an option source', () => {
  const p = compiled(pSel);
  const w = step(p, 'POST', 'shop/order'), src = p.steps.find(s => s.kind === 'source');
  assert.deepEqual(leaf(w.body, 'product_id'), { param: 'product', option: { from: 'r1', select: 'product' } });
  assert.deepEqual(p.params, [{ name: 'product', type: 'string' }]);
  assert.deepEqual(p.steps.map(s => s.kind), ['source', 'write']);
  assert.equal(src.id, 'r1');
});

test('a select whose options are in no answer binds a plain param, as today', () => {
  const cap = structuredClone(pSel);
  cap.events[0] = doc('r1', '/shop/new', '<html><body>no selects here</body></html>');
  const w = step(compiled(cap), 'POST', 'shop/order');
  assert.deepEqual(leaf(w.body, 'product_id'), { param: 'product' });
  assert.deepEqual(compiled(cap).params, [{ name: 'product', type: 'string' }]);
});

const HASH = 'a3f1c2e4b5d6978812ab34cd56ef7890a1b2c3d4e5f60718293a4b5c6d7e8f90';
const p3 = { site: 'shop', origin: O, events: [
  doc('r1', '/p3/cart', '<html><script src="/static/p3.js"></script><input id="sku"><input id="qty"><button>Add</button></html>'),
  input('sku', 'AW-01'), input('qty', '2'),
  req('r2', 'POST', '/graphql', { headers: { 'Content-Type': 'application/json' }, response: '{"data":{"addToCart":{"id":4}}}',
    body: json({ operationName: 'AddToCart', variables: { sku: 'AW-01', qty: 2 }, extensions: { persistedQuery: { version: 1, sha256Hash: HASH } } }) }),
] };
test('P3: a persisted-query hash is a constant; typed number becomes a number param', () => {
  const p = compiled(p3);
  const w = p.steps[0];
  assert.deepEqual(w.body.value.extensions.persistedQuery.sha256Hash, { const: HASH });
  assert.deepEqual(w.body.value.operationName, { const: 'AddToCart' });
  assert.deepEqual(w.body.value.variables.sku, { param: 'sku' });
  assert.deepEqual(w.body.value.variables.qty, { param: 'qty' });
  assert.deepEqual(p.params, [{ name: 'sku', type: 'string' }, { name: 'qty', type: 'number' }]);
  assert.deepEqual(w.expect.keys, ['data']);
});

const KEY = 'k_5e0b7e1c9a2d4f6081b3c5d7e9f1a2b3';
const TS = String(Math.floor((clock + 4000) / 1000));
const P4_BODY = '{"to":"savings","amount":25}';
const SIG = 'c0ffee00' + '1234abcd'.repeat(7);
const p4 = { site: 'shop', origin: O, events: [
  doc('r1', '/p4/transfer', '<html><script src="/static/app.js"></script><input id="to"><input id="amount"><button>Send</button></html>'),
  { kind: 'script', url: O + '/static/app.js', text: `const SIGNING_KEY = '${KEY}';\nasync function send(){/* ... */}` },
  input('to', 'savings'), input('amount', '25'),
  { kind: 'crypto', op: 'importKey', key: 'k1', bytes: KEY, t: t() },
  { kind: 'crypto', op: 'sign', key: 'k1', algorithm: 'HMAC-SHA-256', data: `${TS}\nPOST\n/api/p4/transfer\n${P4_BODY}`, signature: SIG, t: t() },
  req('r2', 'POST', '/api/p4/transfer', { headers: { 'Content-Type': 'application/json', 'X-Ts': TS, 'X-Sig': SIG },
    body: { type: 'text', value: P4_BODY }, response: '{"ok":true}' }),
] };
test('P4: a signature is recomputed from a key located in the site script, never stored', () => {
  const p = compiled(p4);
  const w = p.steps[0];
  assert.deepEqual(header(w, 'X-Ts'), { now: 's' });
  const sig = header(w, 'X-Sig').sign;
  assert.ok(sig, JSON.stringify(header(w, 'X-Sig')));
  assert.equal(sig.algorithm, 'HMAC-SHA-256');
  assert.equal(sig.encoding, 'hex');
  assert.equal(sig.key.script, '/static/app.js');
  assert.ok(sig.key.before.endsWith("SIGNING_KEY = '"), sig.key.before);
  assert.ok(sig.key.after.startsWith("'"), sig.key.after);
  assert.deepEqual(sig.data, [{ ref: 'header', name: 'X-Ts' }, { text: '\n' }, { ref: 'method' }, { text: '\n' }, { ref: 'path' }, { text: '\n' }, { ref: 'body' }]);
  assert.equal(w.body.type, 'text');
  assert.deepEqual(p.params.map(x => x.name).sort(), ['amount', 'to']);
  clean(p, KEY, SIG, KEY.slice(2));
});
test('P4: a key found in no script fails the compile for that field', () => {
  const bad = structuredClone(p4);
  bad.events = bad.events.filter(e => e.kind !== 'script');
  const r = compileProgram(bad);
  assert.equal(r.ok, false);
  assert.ok(r.errors.some(e => /X-Sig/i.test(e.field) && /key/i.test(e.reason)), JSON.stringify(r.errors));
});

const AKEY = 'ak_9c8d7e6f5a4b3c2d', AID = 'kid_1f2e3d4c', ATS = String(Math.floor((clock + 4000) / 1000));
const A_BODY = '{"to":"savings","amount":10}', ASIG = 'badc0ffe'.repeat(7);
const pa = { site: 'shop', origin: O, events: [
  doc('r1', '/pa/transfer', '<html><script src="/static/app.js"></script><input id="to"><input id="amount"><button>Send</button></html>'),
  req('r2', 'GET', '/api/key', { response: `{"key_id":"${AID}","secret":"${AKEY}"}` }),
  { kind: 'crypto', op: 'importKey', key: 'k1', bytes: AKEY, t: t() },
  { kind: 'crypto', op: 'sign', key: 'k1', algorithm: 'HMAC-SHA-256', data: `${ATS}.${A_BODY}`, signature: ASIG, t: t() },
  req('r3', 'POST', '/api/pa/transfer', { headers: { 'Content-Type': 'application/json', 'X-Timestamp': ATS, 'X-Key-Id': AID, 'X-Signature': ASIG },
    body: { type: 'text', value: A_BODY }, response: '{"ok":true}' }),
] };
test('P4: a key the site fetched from an answer binds as a from binding, and its step is kept', () => {
  const p = compiled(pa);
  const src = step(p, 'GET', 'api/key'), w = step(p, 'POST', 'pa/transfer');
  assert.deepEqual(header(w, 'X-Signature'), { sign: {
    algorithm: 'HMAC-SHA-256', encoding: 'hex', key: { from: src.id, json: ['secret'] },
    data: [{ ref: 'header', name: 'X-Timestamp' }, { text: '.' }, { ref: 'body' }] } });
  assert.deepEqual(header(w, 'X-Key-Id'), { from: src.id, json: ['key_id'] });
  assert.deepEqual(header(w, 'X-Timestamp'), { now: 's' });
  assert.deepEqual(p.steps.map(s => s.id), ['r2', 'r3']);
  clean(p, AKEY, AID, ASIG, AKEY.slice(2));
});
test('P4: a key found in no script and no answer fails the compile for that field', () => {
  const bad = structuredClone(pa);
  bad.events[1].response = '{"key_id":"other"}';
  const r = compileProgram(bad);
  assert.equal(r.ok, false);
  assert.deepEqual(r.errors.filter(e => e.field === 'X-Signature').map(e => e.reason), ["signing key not found in any of the site's scripts"]);
});

const NONCE = 'n_9b1c2d3e4f5a6b7c';
const p5 = { site: 'shop', origin: O, events: [
  doc('r1', '/p5/vote', '<html><input type="radio" name="choice" value="a"><button>Vote</button></html>'),
  input('choice', 'b'),
  req('r2', 'GET', '/api/nonce', { response: `{"nonce":"${NONCE}"}` }),
  req('r3', 'POST', '/api/p5/vote', { headers: { 'Content-Type': 'application/json' }, body: json({ choice: 'b', nonce: NONCE }), response: '{"ok":true}' }),
] };
test('P5: a nonce comes from the GET just before, fetched again on every run', () => {
  const p = compiled(p5);
  assert.equal(p.steps.length, 2);
  const [src, w] = p.steps;
  assert.equal(src.kind, 'source');
  assert.ok(pathOf(src).endsWith('api/nonce'));
  assert.deepEqual(leaf(w.body, 'nonce'), { from: src.id, json: ['nonce'] });
  assert.deepEqual(leaf(w.body, 'choice'), { param: 'choice' });
  clean(p, NONCE);
});

const W1 = 'wz_1111aaaa2222bbbb', W2 = 'wz_3333cccc4444dddd';
const p6 = { site: 'shop', origin: O, events: [
  doc('r1', '/p6/wizard', '<html>wizard</html>'),
  input('plan', 'pro'),
  req('r2', 'POST', '/api/p6/start', { body: json({ plan: 'pro' }), response: `{"wizard":"${W1}","step":2}` }),
  input('email', 'a@b.c'),
  req('r3', 'POST', '/api/p6/details', { body: json({ wizard: W1, email: 'a@b.c' }), response: `{"wizard":"${W2}","step":3}` }),
  input('agree', true),
  req('r4', 'POST', '/api/p6/confirm', { body: json({ wizard: W2, agree: true }), response: '{"ok":true,"id":12}' }),
] };
test('P6: each wizard token comes from the previous write in the same run', () => {
  const p = compiled(p6);
  assert.deepEqual(p.steps.map(s => s.kind), ['write', 'write', 'write']);
  const [a, b, c] = p.steps;
  assert.deepEqual(leaf(b.body, 'wizard'), { from: a.id, json: ['wizard'] });
  assert.deepEqual(leaf(c.body, 'wizard'), { from: b.id, json: ['wizard'] });
  assert.deepEqual(leaf(c.body, 'agree'), { const: true });
  assert.deepEqual(p.params.map(x => x.name), ['plan', 'email']);
  assert.deepEqual(a.expect.keys, ['wizard', 'step']);
  clean(p, W1, W2, 'a@b.c');
});

const E_TOKEN = 'tok_e1e1e1e1e1e1e1e1', E_W1 = 'cw_5555eeee', E_W2 = 'cw_6666ffff';
const ORDER = '{"id":7311,"number":"DY-1042","sku":"AW-01","product":"Airwrap","price":649.99,"date":"2026-11-20"}';
const e1 = { site: 'shop', origin: O, events: [
  doc('r1', '/policy', '<html>Our price match policy ...</html>'),
  doc('r2', '/orders/lookup', '<html><input id="number"><input id="email"><button>Look up</button></html>'),
  input('number', 'DY-1042'), input('email', 'randy@example.com'),
  req('r3', 'GET', '/api/orders?number=DY-1042&email=randy%40example.com', { response: ORDER }),
  doc('r4', '/claim?order=7311', `<html><input type="hidden" name="authenticity_token" value="${E_TOKEN}"><button>Start claim</button></html>`),
  req('r5', 'POST', '/api/claim/start', { body: json({ order_id: 7311, authenticity_token: E_TOKEN }), response: `{"wizard":"${E_W1}"}` }),
  input('competitor_url', 'https://shop.example/aw'), input('competitor_price', '499.99'),
  req('r6', 'POST', '/api/claim/details', { body: json({ wizard: E_W1, competitor_url: 'https://shop.example/aw', competitor_price: 499.99 }), response: `{"wizard":"${E_W2}"}` }),
  input('agree', true),
  req('r7', 'POST', '/api/claim/submit', { body: json({ wizard: E_W2, agree: true }), response: '{"claim_id":"C-88","refund":150}' }),
] };
test('E1: the errand compiles to lookup, claim page, three writes; reading the policy is dropped', () => {
  const p = compiled(e1);
  assert.deepEqual(p.steps.map(pathOf).map(x => x.replace(/^\//, '')), ['api/orders', 'claim', 'api/claim/start', 'api/claim/details', 'api/claim/submit']);
  const [lookup, claim, start, details, submit] = p.steps;
  assert.deepEqual(Object.fromEntries(lookup.url.query), { number: { param: 'number' }, email: { param: 'email' } });
  assert.deepEqual(Object.fromEntries(claim.url.query), { order: { from: lookup.id, json: ['id'] } });
  assert.deepEqual(leaf(start.body, 'order_id'), { from: lookup.id, json: ['id'] });
  assert.deepEqual(leaf(start.body, 'authenticity_token'), { from: claim.id, html: { tag: 'input', name: 'authenticity_token' } });
  assert.deepEqual(leaf(details.body, 'wizard'), { from: start.id, json: ['wizard'] });
  assert.deepEqual(leaf(details.body, 'competitor_price'), { param: 'competitor_price' });
  assert.deepEqual(leaf(submit.body, 'wizard'), { from: details.id, json: ['wizard'] });
  assert.deepEqual(p.params.map(x => x.name), ['number', 'email', 'competitor_url', 'competitor_price']);
  assert.deepEqual(p.params.find(x => x.name === 'competitor_price').type, 'number');
  clean(p, E_TOKEN, E_W1, E_W2, 'randy@example.com', 'DY-1042', '499.99');
});

test('E1: a trace on the claim page does not replace the order id from the lookup', () => {
  const c = structuredClone(e1);
  const page = c.events.find(e => e.id === 'r4');
  page.response = '<i aria-hidden="true" data-trace="x7311y" data-note="synthetic"></i>' + page.response;
  const start = step(compiled(c), 'POST', 'api/claim/start');
  assert.deepEqual(leaf(start.body, 'order_id'), { from: 'r3', json: ['id'] });
});

test('a later named input still wins over an earlier JSON value', () => {
  const c = structuredClone(e1);
  const page = c.events.find(e => e.id === 'r4');
  page.response = '<input type="hidden" name="order_id" value="7311">' + page.response;
  const start = step(compiled(c), 'POST', 'api/claim/start');
  assert.deepEqual(leaf(start.body, 'order_id'), { from: 'r4', html: { tag: 'input', name: 'order_id' } });
});

test('when only page text matches, the latest page supplies the new order id on replay', () => {
  const old = req('r1', 'GET', '/history', { via: 'document', response: '<p>Previous order 7311</p>' });
  const page = req('r2', 'GET', '/claim', { via: 'document', response: '<p>Claim for order 7311</p>' });
  const start = req('w1', 'POST', '/api/start', { body: json({ order_id: 7311 }), response: '{}' });
  const p = compiled({ site: 'shop', origin: O, events: [old, page, start] });
  const order = leaf(step(p, 'POST', 'api/start').body, 'order_id');
  assert.equal(order.from, 'r2');
  assert.equal(applies('<p>Claim for order 8422</p>', order), '8422');
});

test('an unrelated balance cannot replace the order code printed on a page', () => {
  const balance = req('r1', 'GET', '/rewards', { response: '{"points":7311}' });
  const page = doc('r2', '/claim', '<p>Order ORD7311X</p>');
  const start = req('w1', 'POST', '/api/start', { body: json({ order_id: 7311 }), response: '{}' });
  const p = compiled({ site: 'shop', origin: O, events: [balance, page, start] });
  const order = leaf(step(p, 'POST', 'api/start').body, 'order_id');
  assert.equal(order.from, 'r2');
  assert.equal(applies('<p>Order ORD8422X</p>', order), '8422');
});

test('a lookup cannot bring back a failed write via its query', () => {
  const refused = req('w0', 'POST', '/api/start', { status: 422, response: '{"reference":4321}' });
  const lookup = req('r1', 'GET', '/api/order?ref=4321', { response: ORDER });
  const page = doc('r2', '/claim', '<p>Order ORD7311X</p>');
  const start = req('w1', 'POST', '/api/start', { body: json({ order_id: 7311 }), response: '{}' });
  const p = compiled({ site: 'shop', origin: O, events: [refused, lookup, page, start] });
  assert.deepEqual(p.steps.map(s => s.id), ['r2', 'w1']);
  assert.equal(leaf(step(p, 'POST', 'api/start').body, 'order_id').from, 'r2');
});

test('a newer lookup across a write rules out an older unlinked order id', () => {
  const old = req('r1', 'GET', '/api/orders?scope=old', { response: ORDER });
  const change = req('w0', 'POST', '/switch', { body: json({ scope: 'current' }), response: '{}' });
  const current = req('r2', 'GET', '/api/orders?scope=current', { response: ORDER });
  const page = doc('r3', '/claim', '<p>Order ORD7311X</p>');
  const start = req('w1', 'POST', '/api/start', { body: json({ order_id: 7311 }), response: '{}' });
  const p = compiled({ site: 'shop', origin: O, events: [old, change, current, page, start] });
  const order = leaf(step(p, 'POST', 'api/start').body, 'order_id');
  assert.equal(order.from, 'r3');
  assert.equal(applies('<p>Order ORD8422X</p>', order), '8422');
});

test('a generic id cannot override an explicit order_id that disagrees', () => {
  const lookup = req('r1', 'GET', '/api/orders', { response: '{"id":7311,"order_id":9000,"sku":"AW-01"}' });
  const page = doc('r2', '/claim?sku=AW-01', '<p>Order ORD7311X</p>');
  const start = req('w1', 'POST', '/api/start', { body: json({ order_id: 7311 }), response: '{}' });
  const p = compiled({ site: 'shop', origin: O, events: [lookup, page, start] });
  const order = leaf(step(p, 'POST', 'api/start').body, 'order_id');
  assert.equal(order.from, 'r2');
  assert.equal(applies('<p>Order ORD8422X</p>', order), '8422');
});

test('a profile id cannot shadow the order lookup used to open the claim', () => {
  const order = req('r1', 'GET', '/api/orders', { response: ORDER });
  const profile = req('r2', 'GET', '/profile', { response: '{"id":7311,"name":"June"}' });
  const page = doc('r3', '/claim?sku=AW-01', '<i data-trace="x7311y"></i>');
  const start = req('w1', 'POST', '/api/start', { body: json({ order_id: 7311, name: 'June' }), response: '{}' });
  const p = compiled({ site: 'shop', origin: O, events: [order, profile, page, start] });
  const body = step(p, 'POST', 'api/start').body;
  assert.deepEqual(leaf(body, 'order_id'), { from: 'r1', json: ['id'] });
  assert.deepEqual(leaf(body, 'name'), { from: 'r2', json: ['name'] });
});

test('a number from a successful write still comes from that write', () => {
  const preview = req('r1', 'GET', '/preview', { response: ORDER });
  const create = req('w1', 'POST', '/create', { body: json({ sku: 'AW-01' }), response: 'Created ORD7311X!' });
  const confirm = req('w2', 'POST', '/confirm', { body: json({ order_id: 7311 }), response: '{}' });
  const p = compiled({ site: 'shop', origin: O, events: [preview, create, confirm] });
  const order = leaf(step(p, 'POST', 'confirm').body, 'order_id');
  assert.equal(order.from, 'w1');
  assert.equal(applies('Created ORD8422X!', order), '8422');
});

test('a nested customer id is not the order id of the lookup result', () => {
  const lookup = req('r1', 'GET', '/api/orders', { response: '{"id":9000,"sku":"AW-01","customer":{"id":7311}}' });
  const page = doc('r2', '/claim?sku=AW-01', '<p>Order ORD7311X</p>');
  const start = req('w1', 'POST', '/api/start', { body: json({ order_id: 7311 }), response: '{}' });
  const p = compiled({ site: 'shop', origin: O, events: [lookup, page, start] });
  const order = leaf(step(p, 'POST', 'api/start').body, 'order_id');
  assert.equal(order.from, 'r2');
  assert.equal(applies('<p>Order ORD8422X</p>', order), '8422');
});

test('a generic id does not select a profile unrelated to the page', () => {
  const profile = req('r1', 'GET', '/profile', { response: '{"id":7311}' });
  const page = doc('r2', '/claim', '<p>Order ORD7311X</p>');
  const start = req('w1', 'POST', '/api/start', { body: json({ id: 7311 }), response: '{}' });
  const p = compiled({ site: 'shop', origin: O, events: [profile, page, start] });
  const order = leaf(step(p, 'POST', 'api/start').body, 'id');
  assert.equal(order.from, 'r2');
  assert.equal(applies('<p>Order ORD8422X</p>', order), '8422');
});

test('a typed SKU keeps the page that depends on it', () => {
  const lookup = req('r1', 'GET', '/api/orders', { response: ORDER });
  const sku = input('sku', 'USER-01');
  const page = doc('r2', '/claim?sku=USER-01', '<p>Order ORD7311X</p>');
  const start = req('w1', 'POST', '/api/start', { body: json({ order_id: 7311 }), response: '{}' });
  const p = compiled({ site: 'shop', origin: O, events: [lookup, sku, page, start] });
  assert.deepEqual(p.params.map(p => p.name), ['sku']);
  assert.deepEqual(p.steps.map(s => s.id), ['r2', 'w1']);
  assert.equal(leaf(step(p, 'POST', 'api/start').body, 'order_id').from, 'r2');
});

test('a different origin cannot supply an unlinked order id', () => {
  const lookup = req('r1', 'GET', '/api/orders', { url: 'http://127.0.0.1:5556/api/orders', response: ORDER });
  const page = doc('r2', '/claim', '<p>Order ORD7311X</p>');
  const start = req('w1', 'POST', '/api/start', { body: json({ order_id: 7311 }), response: '{}' });
  const p = compiled({ site: 'shop', origin: O, events: [lookup, page, start] });
  assert.equal(leaf(step(p, 'POST', 'api/start').body, 'order_id').from, 'r2');
});

test('a matching reference in a refused write does not bring that write back into the errand', () => {
  const lookup = req('r1', 'GET', '/api/orders', { response: ORDER });
  const failed = req('w0', 'POST', '/api/start', { body: json({ order_id: null }), status: 422, response: '{"reference":7311}' });
  const page = req('r2', 'GET', '/claim', { via: 'document', response: '<i data-trace="x7311y"></i>' });
  const start = req('w1', 'POST', '/api/start', { body: json({ order_id: 7311 }), response: '{}' });
  const p = compiled({ site: 'shop', origin: O, events: [lookup, failed, page, start] });
  assert.deepEqual(p.steps.map(s => s.id), ['r1', 'w1']);
  assert.deepEqual(leaf(step(p, 'POST', 'api/start').body, 'order_id'), { from: 'r1', json: ['id'] });
});

test('a short number echoed under the same key comes from the earlier answer', () => {
  const quote = req('r1', 'POST', '/api/shipping', { body: json({ qty: 2 }), response: '{"total":35}' });
  const pay = req('w1', 'POST', '/api/pay', { body: json({ total: 35 }), response: '{"ok": true}' });
  const body = step(compiled({ site: 's', origin: O, events: [quote, pay] }), 'POST', 'api/pay').body;
  assert.deepEqual(leaf(body, 'total'), { from: 'r1', json: ['total'] });
});

test('a short number that is not under the same key, or is typed, stays what it is now', () => {
  const quote = req('r1', 'POST', '/api/shipping', { body: json({ qty: 2 }), response: '{"fee":35}' });
  const pay = req('w1', 'POST', '/api/pay', { body: json({ total: 35 }), response: '{"ok": true}' });
  assert.deepEqual(leaf(step(compiled({ site: 's', origin: O, events: [quote, pay] }), 'POST', 'api/pay').body, 'total'), { const: 35 });
  const typed = step(compiled({ site: 's', origin: O, events: [quote, input('total', '35'), pay] }), 'POST', 'api/pay').body;
  assert.deepEqual(leaf(typed, 'total'), { param: 'total' });
});

const BEARER = 'bt_4c8d1e7a9f2b6c';
test('an Authorization scheme carries its token as a from binding with a prefix', () => {
  const token = req('r1', 'POST', '/api/token', { body: json({ grant: 'password' }), response: `{"access_token":"${BEARER}","expires_in":60}` });
  const write = req('w1', 'POST', '/api/order', { headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${BEARER}` },
    body: json({ sku: 'AW-01' }), response: '{"ok": true}' });
  const w = step(compiled({ site: 's', origin: O, events: [token, write] }), 'POST', 'api/order');
  assert.deepEqual(header(w, 'Authorization'), { from: 'r1', json: ['access_token'], prefix: 'Bearer ' });
  clean(compiled({ site: 's', origin: O, events: [token, write] }), BEARER);
});

test('only a credential header is split at its scheme: two words of body text are not', () => {
  const page = req('r1', 'GET', '/page', { response: '<p>We ship today</p>' });
  const write = req('w1', 'POST', '/api/note', { headers: { 'Content-Type': 'application/json' },
    body: json({ note: 'Ship today' }), response: '{"ok": true}' });
  const w = step(compiled({ site: 's', origin: O, events: [page, write] }), 'POST', 'api/note');
  assert.deepEqual(w.body.value.note, { const: 'Ship today' });
});

test('a scheme whose token is seen nowhere still fails the compile', () => {
  const write = req('w1', 'POST', '/api/order', { headers: { Authorization: `Bearer ${BEARER}` }, body: json({ sku: 'AW-01' }), response: '{"ok": true}' });
  const r = compileProgram({ site: 's', origin: O, events: [write] });
  assert.equal(r.ok, false);
  assert.ok(r.errors.some(e => e.field === 'Authorization' && /credential/i.test(e.reason)), JSON.stringify(r.errors));
});

test('a credential-named constant fails the compile for that field', () => {
  const bad = structuredClone(p2);
  bad.events[2].headers['X-Auth-Token'] = 'zz_unexplained_value_77';
  const r = compileProgram(bad);
  assert.equal(r.ok, false);
  assert.ok(r.errors.some(e => e.field === 'X-Auth-Token' && /credential|secret|token/i.test(e.reason)), JSON.stringify(r.errors));
});

test('a value found nowhere else, shaped like a UUID, is generated fresh', () => {
  const c = structuredClone(p2);
  c.events[2].headers['Idempotency-Key'] = '3b241101-e2bb-4255-8caf-4136c566a962';
  const p = compiled(c);
  assert.deepEqual(header(p.steps[0], 'Idempotency-Key'), { uuid: true });
});

test('a timestamp in milliseconds is now', () => {
  const c = structuredClone(p5);
  c.events[3].body.value.at = c.events[3].t - 30;
  const p = compiled(c);
  assert.deepEqual(leaf(p.steps[1].body, 'at'), { now: 'ms' });
});

test('an id in a path segment comes from an earlier response', () => {
  const c = { site: 'shop', origin: O, events: [
    req('r1', 'GET', '/api/orders?number=DY-1042', { response: ORDER }),
    req('r2', 'POST', '/api/orders/7311/cancel', { body: json({ reason: 'changed mind' }), response: '{"ok":true}' }),
  ] };
  c.events.splice(1, 0, input('number', 'DY-1042'), input('reason', 'changed mind'));
  const p = compiled(c);
  const w = p.steps[1];
  assert.deepEqual(w.url.path.filter(x => typeof x !== 'string'), [{ from: p.steps[0].id, json: ['id'] }]);
});

test('compile is a pure function: same capture, same program; input not mutated', () => {
  const before = JSON.stringify(e1);
  assert.equal(JSON.stringify(compiled(e1)), JSON.stringify(compiled(e1)));
  compileProgram(e1);
  assert.equal(JSON.stringify(e1), before);
});

test('protocol headers are constants even when their text appears in an earlier answer', () => {
  const page = doc('d1', '/settings', '<script>fetch("/api/save", {headers: {"Content-Type": "application/json", "Accept": "application/json"}})</script>');
  const save = req('w1', 'POST', '/api/save', { headers: { 'Content-Type': 'application/json', 'Accept': 'application/json',
    'X-Requested-With': 'XMLHttpRequest' }, body: json({ colour: 'teal' }), response: '{"ok": true}' });
  const program = compiled({ site: 's', origin: O, events: [page, input('colour', 'teal'), save] });
  const s = step(program, 'POST', 'api/save');
  for (const name of ['Content-Type', 'Accept', 'X-Requested-With'])
    assert.ok('const' in header(s, name) && Object.keys(header(s, name)).length === 1, `${name}: ${JSON.stringify(header(s, name))}`);
  assert.deepEqual(program.steps.map(x => x.id), ['w1'], 'a page nothing takes a value from is dropped');
});

test('a header shaped like a path is still searched; a media type with parameters is a constant', () => {
  const list = req('r1', 'GET', '/api/list', { response: '{"next": "orders/7311"}' });
  const save = req('w1', 'POST', '/api/save', { headers: { 'X-Resource': 'orders/7311', 'X-Body-Type': 'text/plain; charset=utf-8' },
    body: json({ ok: 1 }), response: '{}' });
  const s = step(compiled({ site: 's', origin: O, events: [list, save] }), 'POST', 'api/save');
  assert.deepEqual(header(s, 'X-Resource'), { from: 'r1', json: ['next'] });
  assert.deepEqual(header(s, 'X-Body-Type'), { const: 'text/plain; charset=utf-8' });
});

test('a typed number is a param in whatever form the page sends it', () => {
  // A person types 459.00; the page sends Number(value), 459. Matching only the text would bake in 459.
  const save = req('w1', 'POST', '/api/offer', { body: json({ amount: 459, label: '7.50', qty: 3 }), response: '{"ok": true}' });
  const program = compiled({ site: 's', origin: O, events: [input('amount', '459.00'), input('label', '7.5'), input('qty', ' 3 '), save] });
  const body = step(program, 'POST', 'api/offer').body;
  assert.deepEqual(leaf(body, 'amount'), { param: 'amount' });
  assert.deepEqual(leaf(body, 'qty'), { param: 'qty' });
  assert.deepEqual(leaf(body, 'label'), { const: '7.50' }, 'a string sent is matched as text: 7.5 typed is not 7.50 sent');
  assert.equal(program.params.find(p => p.name === 'amount').type, 'number');
});

test('a write the site refused, that nothing takes a value from, is not part of the errand', () => {
  // An agent's first try fails (no order yet), then it does it right: only the right try is the program.
  const early = req('w0', 'POST', '/api/start', { body: json({ order: null }), status: 422, response: '{"error": "no order"}' });
  const look = req('r1', 'GET', '/api/orders?number=A-1', { response: '{"id": 7311}' });
  const start = req('w1', 'POST', '/api/start', { body: json({ order: 7311 }), response: '{"token": "tk_9f8e7d6c5b4a"}' });
  const finish = req('w2', 'POST', '/api/finish', { body: json({ token: 'tk_9f8e7d6c5b4a' }), response: '{"ok": true}' });
  const program = compiled({ site: 's', origin: O, events: [input('note', 'first try'), { ...early, body: json({ order: null, note: 'first try' }) },
    input('number', 'A-1'), look, start, finish] });
  assert.deepEqual(program.steps.map(x => x.id), ['r1', 'w1', 'w2']);
  assert.deepEqual(program.params.map(p => p.name), ['number'], 'a param only the refused try took goes with it');
  assert.deepEqual(step(program, 'POST', 'api/finish').expect.status, [200, 299]);
});

test('a refused write a later step depends on stays, with its own status expected', () => {
  const probe = req('w0', 'POST', '/api/check', { body: json({ x: 1 }), status: 409, response: '{"retry": "rt_4b3c2d1e0f9a"}' });
  const go = req('w1', 'POST', '/api/go', { body: json({ retry: 'rt_4b3c2d1e0f9a' }), response: '{"ok": true}' });
  const program = compiled({ site: 's', origin: O, events: [probe, go] });
  assert.deepEqual(program.steps.map(x => x.id), ['w0', 'w1']);
});

test('a typed value the page transformed is refused, never baked in', () => {
  // The page uppercases the code and collapses the street's spacing before sending: neither is the text
  // typed, so neither can be a param, and a constant would send the old values forever.
  const save = req('w1', 'POST', '/api/address', { body: json({ code: 'DY-1042', street: '12 main st', note: 'ok' }), response: '{}' });
  const r = compileProgram(structuredClone({ site: 's', origin: O, events: [
    input('code', 'dy-1042'), input('street', '12  Main St'), save] }));
  assert.equal(r.ok, false);
  const fields = r.errors.map(e => e.field).sort();
  assert.deepEqual(fields, ['code', 'street']);
  for (const e of r.errors) {
    assert.ok(/typed/.test(e.reason), e.reason);
    assert.ok(!e.reason.includes('dy-1042') && !e.reason.includes('Main'), 'the reason names fields, not what was typed');
  }
});

test('short or unrelated typed values do not trip the audit', () => {
  const save = req('w1', 'POST', '/api/order', { body: json({ size: 'M', mode: 'Express', qty: 3 }), response: '{}' });
  const program = compiled({ site: 's', origin: O, events: [input('size', 'm'), input('qty', '3'), input('search', 'express shipping'), save] });
  assert.deepEqual(leaf(step(program, 'POST', 'api/order').body, 'mode'), { const: 'Express' });
});

test('a cookie marker inside a JSON body binds as the cookie at that place', () => {
  const write = req('w1', 'POST', '/api/p7/login', { headers: { 'Content-Type': 'application/json' },
    body: json({ account: 'x', nonce: { $cookie: 'k5_nonce' } }), response: '{"ok": true}' });
  const body = step(compiled({ site: 's', origin: O, events: [write] }), 'POST', 'p7/login').body;
  assert.deepEqual(body.value.nonce, { cookie: 'k5_nonce' });
  assert.deepEqual(body.value.account, { const: 'x' });
});

test('a multipart body keeps multipart and binds its pairs as usual', () => {
  const save = req('w1', 'POST', '/api/p8/upload', { body: { type: 'form', multipart: true,
    pairs: [['name', 'report'], ['ref', 'rt_4b3c2d1e0f9a']] }, response: '{"ok": true}' });
  const look = req('r1', 'GET', '/api/p8/thing', { response: '{"id": "rt_4b3c2d1e0f9a"}' });
  const body = step(compiled({ site: 's', origin: O, events: [look, save] }), 'POST', 'p8/upload').body;
  assert.equal(body.multipart, true);
  assert.deepEqual(leaf(body, 'name'), { const: 'report' });
  assert.deepEqual(leaf(body, 'ref'), { from: 'r1', json: ['id'] });
});

test('a file part fails the compile for that field and is never dropped', () => {
  const save = req('w1', 'POST', '/api/p8/upload', { body: { type: 'form', multipart: true,
    pairs: [['name', 'report'], ['avatar', { file: true }]] }, response: '{"ok": true}' });
  const r = compileProgram({ site: 's', origin: O, events: [save] });
  assert.equal(r.ok, false);
  assert.ok(r.errors.some(e => e.field === 'avatar' && e.reason === 'a file part is not compiled'), JSON.stringify(r.errors));
});

test('a form post with no following document stays a step without follow', () => {
  const save = req('r1', 'POST', '/api/save', { via: 'form', body: { type: 'form', pairs: [['a', 'b']] }, response: '{"ok": true}' });
  const s = step(compiled({ site: 's', origin: O, events: [save] }), 'POST', 'api/save');
  assert.ok(!('follow' in s), JSON.stringify(s));
});

const C_STATE = 'st_7f3a9c1e';
const p9 = { site: 'shop', origin: O, events: [
  doc('r1', '/k2/connect', '<html><form method="post" action="/k2/connect"><input name="service" value="k2"></form></html>'),
  input('service', 'k2'),
  req('r2', 'POST', '/k2/connect', { via: 'form', status: 303,
    body: { type: 'form', pairs: [['service', 'k2']] } }),
  doc('r3', `/k2/authorize?state=${C_STATE}&service=k2`, `<html><form method="post" action="/k2/authorize"><input type="hidden" name="state" value="${C_STATE}"><button>Allow</button></form></html>`),
  input('state', C_STATE),
  req('r4', 'POST', '/k2/authorize', { via: 'form', body: { type: 'form', pairs: [['state', C_STATE]] }, response: '<html>connected</html>' }),
] };
test('a form landing on a document is the form\'s answer: follow, and the state comes from it', () => {
  const events = structuredClone(p9.events).filter(e => e.kind !== 'input');
  events.forEach((e, i) => { e.t = i * 400; });  // a real capture orders by time; the fixtures here would not
  const p = compiled({ site: 'shop', origin: O, events });
  const [connect, authorize] = p.steps;
  assert.equal(connect.id, 'r2');
  assert.equal(connect.follow, true);
  assert.equal(authorize.follow, undefined);
  assert.deepEqual(leaf(authorize.body, 'state'), { from: connect.id, html: { tag: 'input', name: 'state' } });
  assert.ok(!p.steps.some(s => s.id === 'r3'), 'the landing document is a step of its own');
  clean(p, C_STATE);
});

test('a form post that lands on a page and that nothing reads from is still a write', () => {
  const p = compiled({ site: 'shop', origin: O, events: [
    doc('r1', '/contact', '<html><form method="post" action="/contact"><input name="subject"></form></html>'),
    input('subject', 'Wrong label'),
    req('r2', 'POST', '/contact', { via: 'form', status: 302, body: { type: 'form', pairs: [['subject', 'Wrong label']] } }),
    doc('r3', '/contact?sent=1', '<html><p>Message sent</p></html>'),
  ] });
  const post = p.steps.find(s => s.id === 'r2');
  assert.ok(post, 'the form post is gone from the program');
  assert.equal(post.kind, 'write');
  assert.equal(post.follow, true);
});

test('a JSON Patch value that is an object is walked, so a typed value inside stays a param', () => {
  const p = compiled({ site: 'shop', origin: O, events: [
    input('title', 'Bridges of Ghent'),
    req('w1', 'PATCH', '/api/doc', { headers: { 'Content-Type': 'application/json-patch+json' },
      body: json([{ op: 'add', path: '/meta', value: { title: 'Bridges of Ghent', lang: 'nl' } }]), response: '{"ok": true}' }),
  ] });
  const w = p.steps.find(s => s.id === 'w1');
  assert.deepEqual(w.body.value[0].value.title, { param: 'title' });
});

const PATCH = { op: 'test', path: '/version', value: 3 };
// A fixture t is only far from capture time when a test needs it, else the value binds as now.
const then = t => t - 4000;
test('a JSON Patch value is keyed by its path\'s last segment', () => {
  const profile = { ...req('r1', 'GET', '/api/profile', { response: '{"bio":"hi","version":3}' }), t: then() };
  const patch = req('w1', 'POST', '/api/profile', { headers: { 'Content-Type': 'application/json' },
    body: { type: 'text', value: JSON.stringify([PATCH, { op: 'replace', path: '/bio', value: 'new bio' }]) }, response: '{"ok": true}' });
  const body = step(compiled({ site: 's', origin: O, events: [profile, patch] }), 'POST', 'api/profile').body;
  assert.deepEqual(body.value[0].value, { from: 'r1', json: ['version'] });
  assert.deepEqual(body.value[0].path, { const: '/version' }, 'the patch itself is not rewritten');
  assert.deepEqual(body.value[1].value, { const: 'new bio' });
});

test('a JSON Patch value typed by the person stays a param', () => {
  const profile = { ...req('r1', 'GET', '/api/profile', { response: '{"bio":"hi","version":3}' }), t: then() };
  const patch = req('w1', 'POST', '/api/profile', { headers: { 'Content-Type': 'application/json' },
    body: { type: 'text', value: JSON.stringify([PATCH, { op: 'replace', path: '/bio', value: 'new bio' }]) }, response: '{"ok": true}' });
  const body = step(compiled({ site: 's', origin: O, events: [profile, input('bio', 'new bio'), patch] }), 'POST', 'api/profile').body;
  assert.deepEqual(body.value[1].value, { param: 'bio' });
});

test('a JSON Patch value whose path names no key stays what it is now', () => {
  const other = { ...req('r1', 'GET', '/api/other', { response: '{"version":3}' }), t: then() };
  const patch = req('w1', 'POST', '/api/profile', { headers: { 'Content-Type': 'application/json' },
    body: { type: 'text', value: JSON.stringify([PATCH]) }, response: '{"ok": true}' });
  const body = step(compiled({ site: 's', origin: O, events: [other, patch] }), 'POST', 'api/profile').body;
  assert.deepEqual(body.value[0].value, { const: 3 });
});

// What the runner's fromValue would get from an answer, for asserting a binding reproduces its value.
const applies = (answer, b) => {
  if ('const' in b) return b.const;
  if (b.json) { let n = answer; for (const seg of b.json) n = n[seg]; return String(n); }
  if (b.html) {
    for (const tag of answer.match(new RegExp('<' + b.html.tag + '\\b[^>]*>', 'gi')) || []) {
      const m = tag.match(new RegExp('(?:^|\\s)' + b.html.name + '\\s*=\\s*(?:"([^"]*)"|\'([^\']*)\'|([^\\s>]+))', 'i'));
      if (m) return m[1] !== undefined ? m[1] : (m[2] !== undefined ? m[2] : m[3]);
    }
    return null;
  }
  if (b.around) {
    const s = answer.indexOf(b.around.before);
    if (s < 0) return null;
    const e = answer.indexOf(b.around.after, s + b.around.before.length);
    return e < 0 ? null : answer.slice(s + b.around.before.length, e);
  }
  throw new Error('not a from or const binding: ' + JSON.stringify(b));
};

test('an around whose context first occurs earlier is widened until it extracts the sent value', () => {
  // Both calls carry the same `{operationName: '` context, so the first occurrence extracts the Me call.
  const page = `<html><script>
send({operationName: 'Me', v: 1});
send({operationName: 'AddNote', v: 2});
</script></html>`;
  const doc = req('r1', 'GET', '/notes', { via: 'document', response: page });
  const write = req('w1', 'POST', '/api/notes', { body: json({ operationName: 'AddNote', v: 2 }), response: '{"ok":true}' });
  const p = compiled({ site: 's', origin: O, events: [doc, write] });
  const b = leaf(step(p, 'POST', 'api/notes').body, 'operationName');
  assert.equal(applies(page, b), 'AddNote', JSON.stringify(b));
});

test('an html candidate shadowed by an earlier input of the same name is not used', () => {
  const SECRET = 'nv_9a8b7c6d5e4f';
  const page = `<html><input name="note" value="wrong"><input name="note" value="${SECRET}"><p>end</p></html>`;
  const doc = req('r1', 'GET', '/notes', { via: 'document', response: page });
  const write = req('w1', 'POST', '/api/notes', { body: json({ note: SECRET }), response: '{"ok":true}' });
  const p = compiled({ site: 's', origin: O, events: [doc, write] });
  const b = leaf(step(p, 'POST', 'api/notes').body, 'note');
  assert.ok(!('html' in b), 'the shadowed html binding was used: ' + JSON.stringify(b));
  assert.equal(applies(page, b), SECRET, JSON.stringify(b));
});

test('an ETag response header the write sends back binds as a header binding', () => {
  const ETAG = '"v2_9f8e7d6c5b4a"';
  const doc = req('r1', 'GET', '/api/doc', { response: '<html><p>doc</p></html>', responseHeaders: { etag: ETAG } });
  const write = req('w1', 'POST', '/api/doc', { headers: { 'If-Match': ETAG }, body: json({ note: 'ok' }), response: '{"ok": true}' });
  const p = compiled({ site: 's', origin: O, events: [doc, write] });
  const w = step(p, 'POST', 'api/doc');
  assert.deepEqual(header(w, 'If-Match'), { from: 'r1', header: 'etag' });
  assert.deepEqual(p.steps.map(s => s.id), ['r1', 'w1'], 'the write keeps its source step');
});

test('a set-cookie value in a recording never becomes a header binding', () => {
  // A capture that wrongly held one is ignored: the cookie value never leaves the page.
  const SECRET = 'sid_7c4a9e2f1b8d';
  const doc = req('r1', 'GET', '/api/doc', { response: '{"ok":true}', responseHeaders: { 'set-cookie': SECRET } });
  const write = req('w1', 'POST', '/api/doc', { headers: { 'X-Trace': SECRET }, body: json({ a: 1 }), response: '{"ok": true}' });
  const p = compiled({ site: 's', origin: O, events: [doc, write] });
  assert.deepEqual(header(step(p, 'POST', 'api/doc'), 'X-Trace'), { const: SECRET }, 'the wrongly captured set-cookie was used');
});

test('a step keeps the page its request was sent from, and none when it had no page', () => {
  const events = [input('note', 'x'),
    req('w1', 'POST', '/z2/send', { page: '/z2/compose', body: json({ note: 'x' }), response: '{"ok": true}' }),
    req('w2', 'POST', '/z2/other', { body: json({ a: 1 }), response: '{"ok": true}' })];
  const p = compiled({ site: 's', origin: O, events });
  assert.equal(step(p, 'POST', 'z2/send').page, '/z2/compose');
  assert.ok(!('page' in step(p, 'POST', 'z2/other')), 'a step without a page keeps none');
});

test('a document that set a cookie before a write stays, even when nothing takes a value from it', () => {
  // The site rotated the session on /z4/handle: the daemon saw the cookie change, not a value.
  const handle = req('r1', 'GET', '/z4/handle', { via: 'document', page: '/z4/handle', response: '<html>hello</html>', setCookies: ['sid'] });
  const write = req('w1', 'POST', '/z4/send', { page: '/z4/handle', body: json({ note: 'x' }), response: '{"ok": true}' });
  const p = compiled({ site: 's', origin: O, events: [handle, write] });
  assert.deepEqual(p.steps.map(s => s.id), ['r1', 'w1']);
  assert.equal(p.steps[0].kind, 'source');
  assert.equal(p.steps[0].page, '/z4/handle');
});

test('a document that set no cookie is dropped as today', () => {
  const handle = req('r1', 'GET', '/z4/handle', { via: 'document', page: '/z4/handle', response: '<html>hello</html>', setCookies: [] });
  const write = req('w1', 'POST', '/z4/send', { page: '/z4/handle', body: json({ note: 'x' }), response: '{"ok": true}' });
  const p = compiled({ site: 's', origin: O, events: [handle, write] });
  assert.deepEqual(p.steps.map(s => s.id), ['w1']);
});

// Found on real sites: each test fails on the compiler before that fix.
test('a form write keeps the page it was posted from, even when nothing takes a value from it', () => {
  const page = doc('d1', '/reg/form', '<form method=post><input name=user></form>');
  const form = req('w1', 'POST', '/reg/form', { via: 'form', page: '/reg/form', body: { type: 'form', pairs: [['user', 'ada']] }, status: 302 });
  const p = compiled({ site: 's', origin: O, events: [page, input('user', 'ada'), form] });
  assert.deepEqual(p.steps.map(s => s.id), ['d1', 'w1']);
  assert.equal(p.steps[0].kind, 'source');
});

test('a page that was an earlier form\'s landing is not fetched again for the next form', () => {
  const page = doc('d1', '/wiz', '<form method=post><input name=a></form>');
  const one = req('w1', 'POST', '/wiz', { via: 'form', page: '/wiz', body: { type: 'form', pairs: [['a', 'first']] }, status: 302 });
  const landing = doc('d2', '/wiz', '<form method=post><input name=b></form>');
  const two = req('w2', 'POST', '/wiz', { via: 'form', page: '/wiz', body: { type: 'form', pairs: [['b', 'second']] }, status: 302 });
  const p = compiled({ site: 's', origin: O, events: [page, input('a', 'first'), one, landing, input('b', 'second'), two] });
  assert.deepEqual(p.steps.map(s => s.id), ['d1', 'w1', 'w2']);
});

test('beacons and socket.io long polls the page sends by itself are not steps', () => {
  const rum = req('n1', 'POST', '/cdn-cgi/rum', { body: json({ siteToken: 'abcdef123456' }) });
  const poll = req('n2', 'POST', '/socket.io/?EIO=4&transport=polling&t=Q9h&sid=xyz', { body: { type: 'text', value: '40' } });
  const write = req('w1', 'POST', '/api/notes', { body: json({ title: 'hello world' }), response: '{"ok": true}' });
  const p = compiled({ site: 's', origin: O, events: [rum, input('title', 'hello world'), poll, write] });
  assert.deepEqual(p.steps.map(s => s.id), ['w1']);
});

test('typed values no request carries, with writes that take no param, are refused: the errand was not seen', () => {
  const beacon = req('n1', 'POST', '/events/push', { response: '' });
  const r = compileProgram({ site: 's', origin: O, events: [input('username', 'Admin'), input('password', 'admin123'), beacon] });
  assert.equal(r.ok, false);
  assert.match(r.errors[0].reason, /no recorded request sent any of them/);
});

test('a search typed into a GET still lets a const-only write compile', () => {
  const search = req('s1', 'GET', '/search?q=git%20guide', { response: '{"items": []}' });
  const add = req('w1', 'POST', '/cart', { body: json({ id: 7 }), response: '{"ok": true}' });
  const p = compiled({ site: 's', origin: O, events: [input('q', 'git guide'), search, add] });
  assert.deepEqual(p.steps.map(s => s.id), ['w1']);
});

test('a cookie sent after an auth scheme binds as that cookie with its prefix', () => {
  const write = req('w1', 'POST', '/books', { headers: { Authorization: { $cookie: 'token', prefix: 'Bearer ' } }, body: json({ isbn: 'x' }), response: '{}' });
  const p = compiled({ site: 's', origin: O, events: [write] });
  assert.deepEqual(header(p.steps[0], 'Authorization'), { cookie: 'token', prefix: 'Bearer ' });
});

test('a request to a sibling host keeps its origin and the credentials mode the page used', () => {
  const api = 'https://api.example.com';
  const write = req('w1', 'POST', '/signup', { body: json({ username: 'ada' }), response: '""', credentials: 'same-origin' });
  write.url = api + '/signup';
  const same = req('w2', 'POST', '/note', { body: json({ n: 'x' }), response: '{}' });
  const p = compiled({ site: 's', origin: O, events: [input('username', 'ada'), write, same] });
  assert.equal(p.steps[0].origin, api);
  assert.equal(p.steps[0].credentials, 'same-origin');
  assert.equal(p.steps[1].origin, undefined);
});

test('text around a value that holds the value itself is not its provenance', () => {
  // An option labelled with its own id: '>37320</option>' after the value only ever finds 37320.
  const page = doc('d1', '/open', '<select id=from><option value="37320">37320</option></select>');
  const write = req('w1', 'POST', '/create?fromAccountId=37320', { response: '{"id": 1}' });
  const p = compiled({ site: 's', origin: O, events: [page, write] });
  const b = step(p, 'POST', 'create').url.query[0][1];
  assert.ok(!('around' in b), JSON.stringify(b));
});

test('a checked box\'s value is not taken from the first input of that name', () => {
  const page = doc('d1', '/order', '<form><input type=checkbox name=topping value=bacon><input type=checkbox name=topping value=onion></form>');
  const form = req('w1', 'POST', '/order', { via: 'form', page: '/order', body: { type: 'form', pairs: [['topping', 'bacon']] }, status: 302 });
  const p = compiled({ site: 's', origin: O, events: [page, input('topping', true), form] });
  assert.deepEqual(leaf(step(p, 'POST', 'order').body, 'topping'), { const: 'bacon' });
});

test('a select with only an id maps its label to the option value', () => {
  const page = doc('d1', '/open', '<select id="type" class="input"><option value="0">CHECKING</option><option value="1">SAVINGS</option></select>');
  const write = req('w1', 'POST', '/create?newAccountType=1', { response: '{"id": 1}' });
  const p = compiled({ site: 's', origin: O, events: [page, chosen('type', '1', 'SAVINGS'), write] });
  assert.deepEqual(step(p, 'POST', 'create').url.query[0][1], { param: 'type', option: { from: 'd1', select: 'type' } });
});

test('a UUID the page made without version bits is fresh on every run', () => {
  const write = req('w1', 'POST', '/addtocart', { body: json({ id: 'e374fe15-e257-9940-fb17-c3f4b0c133f5', prod_id: 1 }), response: '' });
  const p = compiled({ site: 's', origin: O, events: [write] });
  assert.deepEqual(leaf(p.steps[0].body, 'id'), { uuid: true });
});

test('a token the app keeps in localStorage binds as that item, with its scheme when it has one', () => {
  const write = req('w1', 'POST', '/notes', { headers: { 'x-auth-token': { $storage: 'token' }, Authorization: { $storage: 'jwt', prefix: 'Bearer ' } },
    body: json({ title: 'hello world', owner: { $storage: 'uid' } }), response: '{}' });
  const p = compiled({ site: 's', origin: O, events: [input('title', 'hello world'), write] });
  assert.deepEqual(header(p.steps[0], 'x-auth-token'), { storage: 'token' });
  assert.deepEqual(header(p.steps[0], 'Authorization'), { storage: 'jwt', prefix: 'Bearer ' });
  assert.deepEqual(leaf(p.steps[0].body, 'owner'), { storage: 'uid' });
});

test('a form that landed on a page keeps that page\'s path, to check a run lands there too', () => {
  const page = doc('d1', '/login', '<form method=post action=/authenticate><input name=user></form>');
  const form = req('w1', 'POST', '/authenticate', { via: 'form', page: '/login', body: { type: 'form', pairs: [['user', 'tom']] }, status: 302 });
  const landing = doc('d2', '/secure', '<h1>Secure Area</h1>');
  const p = compiled({ site: 's', origin: O, events: [page, input('user', 'tom'), form, landing] });
  assert.equal(step(p, 'POST', 'authenticate').landing, '/secure');
});

test('a sign-in sent back to its own form, then sent again, keeps only the second', () => {
  const page = doc('d1', '/login', '<form method=post action=/authenticate><input name=username><input name=password></form>');
  const one = req('w1', 'POST', '/authenticate', { via: 'form', page: '/login', status: 302,
    body: { type: 'form', pairs: [['username', 'tom'], ['password', 'wrong-one']] } });
  const back = doc('d2', '/login', '<form method=post action=/authenticate><input name=username><input name=password></form><p>invalid</p>');
  const two = req('w2', 'POST', '/authenticate', { via: 'form', page: '/login', status: 302,
    body: { type: 'form', pairs: [['username', 'tom'], ['password', 'right-one']] } });
  const secure = doc('d3', '/secure', '<h1>Secure Area</h1>');
  const p = compiled({ site: 's', origin: O, events: [page, input('username', 'tom'), input('password', 'wrong-one'), one, back,
    input('password', 'right-one'), two, secure] });
  assert.deepEqual(p.steps.filter(s => s.kind === 'write').map(s => s.id), ['w2']);
  assert.equal(p.steps.find(s => s.id === 'w2').landing, '/secure');
});

test('a wizard that posts other fields to the same page keeps every step', () => {
  const page = doc('d1', '/wizard', '<form method=post><input name=name></form>');
  const one = req('w1', 'POST', '/wizard', { via: 'form', page: '/wizard', status: 302, body: { type: 'form', pairs: [['name', 'Ada Umbra']] } });
  const step2 = doc('d2', '/wizard', '<form method=post><input name=city></form>');
  const two = req('w2', 'POST', '/wizard', { via: 'form', page: '/wizard', status: 302, body: { type: 'form', pairs: [['city', 'Vancouver']] } });
  const done = doc('d3', '/wizard/done', '<p>done</p>');
  const p = compiled({ site: 's', origin: O, events: [page, input('name', 'Ada Umbra'), one, step2, input('city', 'Vancouver'), two, done] });
  assert.deepEqual(p.steps.filter(s => s.kind === 'write').map(s => s.id), ['w1', 'w2']);
});

test('a recording begun on another site\'s page runs from the page the errand wrote from', () => {
  const other = { ...doc('d0', '/overview', '<p>another site</p>'), url: 'https://bank.example/overview' };
  const page = { ...doc('d1', '/', '<form id=contact></form>'), url: 'https://shop.example/' };
  const write = { ...req('w1', 'POST', '/api/message', { body: json({ name: 'Ada Umbra' }), response: '{"ok": true}' }), url: 'https://shop.example/api/message' };
  const p = compiled({ site: 's', origin: 'https://bank.example', events: [other, page, input('name', 'Ada Umbra'), write] });
  assert.equal(p.origin, 'https://shop.example');
  assert.equal(p.steps[0].origin, undefined);
});

test('a value the page stored from an answer is stored again after that step', () => {
  const login = req('w1', 'POST', '/Account/v1/Login', { body: json({ userName: 'ada', password: 'pw-ada-1' }),
    response: '{"token": "eyJhbGciOiJIUzI1NiJ9.e30.x", "userId": "f63b2b00-2b9f-4d53-b30b-e9b6221b693d"}' });
  const set1 = { kind: 'set', store: 'cookie', name: 'token', from: 'w1', json: ['token'], attrs: ['path=/'], maxAge: 604800, t: t() };
  const set2 = { kind: 'set', store: 'storage', name: 'uid', from: 'w1', json: ['userId'], t: t() };
  const p = compiled({ site: 's', origin: O, events: [input('userName', 'ada'), input('password', 'pw-ada-1'), login, set1, set2] });
  assert.deepEqual(p.steps[0].sets, [
    { store: 'cookie', name: 'token', value: { from: 'w1', json: ['token'] }, attrs: ['path=/'], maxAge: 604800 },
    { store: 'storage', name: 'uid', value: { from: 'w1', json: ['userId'] } }]);
  clean(p, 'eyJhbGciOiJIUzI1NiJ9.e30.x', 'pw-ada-1');
});

test('a value stored from a beacon\'s answer brings no beacon into the program', () => {
  const page = doc('d1', '/', '<form></form>');
  const beacon = req('b1', 'POST', '/cdn-cgi/rum', { body: json({ x: 1 }), response: '{"sid": "beacon-session-1234"}' });
  const write = req('w1', 'POST', '/api/message', { body: json({ name: 'Ada Umbra' }), response: '{"ok": true}' });
  const set = { kind: 'set', store: 'storage', name: 'sid', from: 'b1', json: ['sid'], t: t() };
  const p = compiled({ site: 's', origin: O, events: [page, beacon, set, input('name', 'Ada Umbra'), write] });
  assert.equal(p.steps.some(st => st.url.path.includes('cdn-cgi')), false);
  assert.equal(p.steps.some(st => st.sets), false);
});

test('the compiler knows nothing of the fixture', () => {
  for (const word of ['p1', 'p2', 'p3', 'p4', 'p5', 'p6', 'authenticity_token', 'X-Sig', 'X-CSRF', 'wizard', 'SIGNING_KEY', 'graphql', 'claim'])
    assert.ok(!js.toLowerCase().includes(word.toLowerCase()), `compileJS mentions ${word}`);
});

let failed = 0;
for (const [name, fn] of tests) {
  try { fn(); console.log('ok  ', name); } catch (e) { failed++; console.log('FAIL', name, '\n     ', e.message.split('\n').slice(0, 6).join('\n      ')); }
}
console.log(failed ? `${failed} of ${tests.length} failed` : `all ${tests.length} passed`);
process.exit(failed ? 1 : 0);
