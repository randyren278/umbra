// The compiler: capture in, program out. Pure JavaScript with no DOM, so the
// daemon runs it in the isolated world and bench/compile/test_compiler.mjs runs the same text in node.
let compileJS = #"""
function compileProgram(capture) {
  const events = capture.events;
  // A form post lands on its document: the browser posted, followed the redirect and showed the page, so
  // the next document event (no other form or document between them) is the form's answer, not a GET of
  // the action URL. A `from` pointing at that document points at the form step instead.
  const landings = new Map();  // document event index → form event index
  const landedForms = new Map();  // form event index → its landing document event index
  for (let i = 0; i < events.length; i++) {
    const e = events[i];
    if (e.kind !== 'request') continue;
    if (e.via === 'form') {
      for (let j = i + 1; j < events.length; j++) {
        const n = events[j];
        if (n.kind !== 'request') continue;
        if (n.via === 'document') { landings.set(j, i); landedForms.set(i, j); break; }
        if (n.via === 'form') break;
      }
    }
  }
  // What a page sends by itself is not the errand: Cloudflare's /cdn-cgi/ beacons and a socket.io
  // (Engine.IO) long poll. Compiled, they are steps that fail for reasons of their own.
  function isNoise(e) {
    let u;
    try { u = new URL(e.url); } catch (err) { return false; }
    return u.pathname.startsWith('/cdn-cgi/') || (u.searchParams.has('EIO') && u.searchParams.get('transport') === 'polling');
  }
  // The program runs from the page the errand's first write was sent from: a recording may begin on
  // another site's page before the errand opens its own.
  const firstWrite = events.findIndex(e => e.kind === 'request' && e.method !== 'GET' && !isNoise(e));
  for (let i = firstWrite - 1; i >= 0; i--) {
    const e = events[i];
    if (e.kind === 'request' && e.via === 'document' && /^https?:/.test(e.url)) { capture.origin = new URL(e.url).origin; break; }
  }
  const params = [];
  const paramSeen = new Set();
  const errors = [];
  const steps = new Map();
  const idToIdx = new Map();
  events.forEach((e, i) => { if (e.kind === 'request') idToIdx.set(e.id, i); });

  // Any UUID shape: pages make their own (demoblaze's guid() sets no version bits), and one no earlier
  // answer holds was made for this request.
  const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  const STEMS = ['token', 'secret', 'passw', 'csrf', 'xsrf', 'sessid', 'sessionid', 'apikey',
    'credential', 'signature', 'nonce', 'jwt', 'verifier', 'passcode', 'auth'];

  function isCredential(name) {
    const n = String(name).toLowerCase();
    return STEMS.some(s => n.includes(s));
  }

  function addParam(name, type) {
    if (!paramSeen.has(name)) { paramSeen.add(name); params.push({ name, type }); }
  }

  function urlPath(url) {
    try { return new URL(url).pathname; } catch (e) {
      const i = url.indexOf('?');
      return i < 0 ? url : url.slice(0, i);
    }
  }

  function originOfUrl(url) {
    try { return new URL(url).origin; } catch (e) { return null; }
  }

  function urlQuery(url) {
    try { return [...new URL(url).searchParams.entries()]; } catch (e) { return []; }
  }

  function numeric(v) {
    if (typeof v === 'number') return Number.isFinite(v) ? v : null;
    if (typeof v === 'string' && /^\d+(\.\d+)?$/.test(v)) return Number(v);
    return null;
  }

  // A person types text ("459.00") and the page may send it as a number (459): a typed string that
  // parses (trimmed) to the sent number is that value. A string sent is matched as text only.
  function typedAsSent(e, value) {
    if (typeof e.value === 'boolean') return false;
    if (String(e.value) === String(value)) return true;
    if (typeof value === 'number' && typeof e.value === 'string') {
      const s = e.value.trim();
      return s !== '' && Number.isFinite(Number(s)) && Number(s) === value;
    }
    return false;
  }

  function attr(tag, name) {
    const m = tag.match(new RegExp('(?:^|\\s)' + name + '\\s*=\\s*(?:"([^"]*)"|\'([^\']*)\'|([^\\s>]+))', 'i'));
    if (!m) return null;
    return m[1] !== undefined ? m[1] : (m[2] !== undefined ? m[2] : m[3]);
  }

  function jsonPath(value, node, path, out) {
    if (Array.isArray(node)) {
      for (let i = 0; i < node.length; i++) jsonPath(value, node[i], path.concat(i), out);
      return;
    }
    if (node !== null && typeof node === 'object') {
      for (const k of Object.keys(node)) jsonPath(value, node[k], path.concat(k), out);
      return;
    }
    if (path.length > 0 && String(node) === value) out.push(path);
  }

  // The runner's own extraction (CompileRunJS.swift's fromValue) of a binding from an answer, with the
  // regex attr parsing above standing in for DOMParser. A candidate is kept only when this gets the
  // recorded value back from the recorded answer: an `around` whose context text first occurs earlier
  // extracts another span, and an earlier tag of the same name shadows a later one.
  function extract(answer, b) {
    if ('json' in b) {
      let node = answer;
      for (const seg of b.json) {
        if (node === null || typeof node !== 'object' || !(seg in node)) return null;
        node = node[seg];
      }
      return node;
    }
    if ('html' in b) {
      for (const tag of answer.match(new RegExp('<' + b.html.tag + '\\b[^>]*>', 'gi')) || []) {
        const name = attr(tag, 'name');
        if (name !== null && name === b.html.name)
          return b.html.tag === 'meta' ? attr(tag, 'content') : attr(tag, 'value');
      }
      return null;
    }
    const start = answer.indexOf(b.around.before);
    if (start < 0) return null;
    const end = answer.indexOf(b.around.after, start + b.around.before.length);
    return end < 0 ? null : answer.slice(start + b.around.before.length, end);
  }

  // A select whose options show names but hold ids: the sent value is an option's value, and the label
  // an option showed is what a person chose. The option's text stands in for its id at run time.
  function optionFrom(value, ev, idx) {
    if (typeof ev.label !== 'string' || ev.label === '') return null;
    for (let i = idx - 1; i >= 0; i--) {
      const e = events[i];
      if (e.kind !== 'request' || typeof e.response !== 'string') continue;
      const html = e.response;
      for (const m of html.matchAll(/<select\b[^>]*>/gi)) {
        const name = attr(m[0], 'name') ?? attr(m[0], 'id');  // capture names a field by its id when it has no name
        if (name === null || name !== ev.field) continue;
        const end = html.indexOf('</select>', m.index);
        if (end < 0) continue;
        for (const opt of html.slice(m.index, end).match(/<option\b[^>]*>[\s\S]*?<\/option>/gi) || []) {
          const v = attr(opt, 'value');
          if (v === null || v !== value) continue;
          if (opt.replace(/<\/?option\b[^>]*>/gi, '').trim() !== ev.label) continue;
          return { from: e.id, select: name };
        }
      }
    }
    return null;
  }

  // Latest response first; values under 4 characters are too easy to match by chance. A candidate the
  // runner would not extract the value from is rejected and the search goes on to older answers.
  function findFrom(value, idx) {
    const takes = (answer, b) => String(extract(answer, b)) === value ? b : null;
    for (let i = idx - 1; i >= 0; i--) {
      const e = events[i];
      if (e.kind !== 'request' || e.response == null) continue;
      let parsed = null;
      try { parsed = JSON.parse(e.response); } catch (err) {}
      if (parsed !== null && typeof parsed === 'object') {
        const out = [];
        jsonPath(value, parsed, [], out);
        for (const path of out) {
          const b = takes(parsed, { from: e.id, json: path });
          if (b) return b;
        }
      } else {
        const html = e.response;
        for (const tag of html.match(/<input\b[^>]*>/gi) || []) {
          const name = attr(tag, 'name'), v = attr(tag, 'value');
          // A checkbox's or radio's value is a choice the person made, not data the page handed over.
          if (/^(checkbox|radio)$/i.test(attr(tag, 'type') || '')) continue;
          if (name != null && v != null && v === value) {
            const b = takes(html, { from: e.id, html: { tag: 'input', name } });
            if (b) return b;
          }
        }
        for (const tag of html.match(/<meta\b[^>]*>/gi) || []) {
          const name = attr(tag, 'name'), content = attr(tag, 'content');
          if (name != null && content != null && content === value) {
            const b = takes(html, { from: e.id, html: { tag: 'meta', name } });
            if (b) return b;
          }
        }
        const at = html.indexOf(value);
        // Context widens until the runner's extraction gets this value back from this answer.
        if (at >= 0) for (const w of [16, 32, 64]) {
          const before = html.slice(Math.max(0, at - w), at), after = html.slice(at + value.length, at + value.length + w);
          // Context that holds the value itself (an option labelled with its own id) only finds that value again.
          if (before.includes(value) || after.includes(value)) continue;
          const b = takes(html, { from: e.id, around: { before, after } });
          if (b) return b;
        }
      }
      // A response header equal to the sent value carries it (an ETag sent back as If-Match). An exact
      // match needs no self-check; set-cookie never becomes a binding, even in a capture that held one.
      for (const hname of Object.keys(e.responseHeaders || {})) {
        const name = String(hname).toLowerCase();
        if (name !== 'set-cookie' && e.responseHeaders[hname] === value) return { from: e.id, header: name };
      }
    }
    return null;
  }

  // A leaf under the key the value is sent under. Only a short value can be traced this way: its own
  // key is what makes the match mean something, and the type has to agree too (35 is not "35").
  function keyPath(name, value, node, path, out) {
    if (Array.isArray(node)) {
      for (let i = 0; i < node.length; i++) keyPath(name, value, node[i], path.concat(i), out);
      return;
    }
    if (node !== null && typeof node === 'object') {
      for (const k of Object.keys(node)) {
        if (k === name && typeof node[k] === typeof value && String(node[k]) === String(value)) out.push(path.concat(k));
        keyPath(name, value, node[k], path.concat(k), out);
      }
    }
  }

  // A document marker can contain the same digits as an order_id by chance. Prefer the
  // matching resource's own id, never a nested id or a number from a different endpoint.
  function pageID(page, name, value, idx) {
    const resource = typeof name === 'string' && name.match(/^(.+?)(?:_id|Id)$/)?.[1].toLowerCase();
    if (!resource) return null;
    const origin = originOfUrl(events[idx].url);
    const linked = new Set();
    // Replacing a page must not discard a parameter or another input it needs.
    for (const b of [...page.url.path, ...page.url.query.map(pair => pair[1]), ...page.headers.map(pair => pair[1])]) {
      if (typeof b === 'string' || 'const' in b) continue;
      if (!b.json) return null;
      linked.add(b.from);
    }
    if (linked.size > 1) return null;
    let found = null;
    for (let i = idx - 1; i >= 0; i--) {
      const e = events[i];
      if (e.kind !== 'request' || e.method !== 'GET' || !(e.status >= 200 && e.status < 300) ||
          landings.has(i) || isNoise(e) || originOfUrl(e.url) !== origin) continue;
      if (linked.size && !linked.has(e.id)) continue;
      const endpoint = urlPath(e.url).toLowerCase().split('/').filter(Boolean).at(-1);
      if (endpoint !== resource && endpoint !== resource + 's') continue;
      let data;
      try { data = JSON.parse(e.response); } catch (err) { continue; }
      const key = data && Object.hasOwn(data, name) ? name : 'id';
      if (data?.[key] !== value) continue;
      // A matching read after a write makes an earlier lookup ambiguous. Adding that
      // read could also replay a refused write it depends on.
      if (found || (!linked.size && i >= firstWrite)) return null;
      found = { from: e.id, json: [key] };
    }
    return found;
  }

  // `url` narrows the search to that answer: a JSON Patch value comes from the resource it patches.
  function findFromKeyed(name, value, idx, url) {
    if (name == null) return null;
    for (let i = idx - 1; i >= 0; i--) {
      const e = events[i];
      if (e.kind !== 'request' || e.response == null) continue;
      if (url != null && urlPath(e.url) !== urlPath(url)) continue;
      let parsed = null;
      try { parsed = JSON.parse(e.response); } catch (err) {}
      if (parsed === null || typeof parsed !== 'object') continue;
      const out = [];
      keyPath(name, value, parsed, [], out);
      for (const path of out) {
        const b = { from: e.id, json: path };
        if (String(extract(parsed, b)) === String(value)) return b;
      }
    }
    return null;
  }

  // `Bearer <token>`: the scheme is the site's fixed text, so only the token has provenance and the
  // runner puts the scheme back in front of it.
  function schemeSplit(value) {
    const m = /^([A-Za-z0-9_-]+) (\S{4,})$/.exec(value);
    return m ? { prefix: m[1] + ' ', token: m[2] } : null;
  }

  function signEvent(sig, idx) {
    for (let i = idx - 1; i >= 0; i--) {
      const e = events[i];
      if (e.kind === 'crypto' && e.op === 'sign' && e.signature === sig) return e;
    }
    return null;
  }

  // Rebuild the signed data string from this request's own parts: longest candidate first, else text.
  function signData(data, ev, skipName) {
    const candidates = [];
    for (const hname of Object.keys(ev.headers || {})) {
      if (hname.toLowerCase() === String(skipName).toLowerCase()) continue;
      const hval = ev.headers[hname];
      if (typeof hval === 'string' && hval.length > 0) candidates.push({ s: hval, part: { ref: 'header', name: hname } });
    }
    const path = urlPath(ev.url);
    candidates.push({ s: ev.method, part: { ref: 'method' } });
    if (path) candidates.push({ s: path, part: { ref: 'path' } });
    if (ev.body && ev.body.type === 'text' && typeof ev.body.value === 'string' && ev.body.value.length > 0)
      candidates.push({ s: ev.body.value, part: { ref: 'body' } });
    const parts = [];
    let i = 0;
    while (i < data.length) {
      let best = null;
      for (const c of candidates)
        if (data.startsWith(c.s, i) && (best === null || c.s.length > best.s.length)) best = c;
      if (best) { parts.push(best.part); i += best.s.length; }
      else {
        const last = parts.length ? parts[parts.length - 1] : null;
        if (last && 'text' in last) last.text += data[i]; else parts.push({ text: data[i] });
        i++;
      }
    }
    return parts;
  }

  function signBinding(sig, name, ev, idx, value) {
    let imp = null;
    for (let i = 0; i < idx; i++) {
      const e = events[i];
      if (e.kind === 'crypto' && e.op === 'importKey' && e.key === sig.key) { imp = e; break; }
    }
    if (imp && typeof imp.bytes === 'string' && imp.bytes.length > 0) {
      let script = null;
      for (const e of events)
        if (e.kind === 'script' && typeof e.text === 'string' && e.text.includes(imp.bytes)) { script = e; break; }
      if (script) {
        const at = script.text.indexOf(imp.bytes);
        return { sign: {
          algorithm: sig.algorithm,
          encoding: 'hex',
          key: {
            script: urlPath(script.url),
            before: script.text.slice(Math.max(0, at - 24), at),
            after: script.text.slice(at + imp.bytes.length, at + imp.bytes.length + 8)
          },
          data: signData(sig.data, ev, name)
        } };
      }
    }
    // The site fetches the key itself (GET /api/key): the key comes from that answer, and its step stays.
    const f = imp && typeof imp.bytes === 'string' && imp.bytes.length >= 4 ? findFrom(imp.bytes, idx) : null;
    if (f) {
      const j = idToIdx.get(f.from);
      if (j !== undefined) buildStep(j);
      return { sign: { algorithm: sig.algorithm, encoding: 'hex', key: f, data: signData(sig.data, ev, name) } };
    }
    errors.push({ step: ev.id, field: name, reason: "signing key not found in any of the site's scripts" });
    return { const: value };
  }

  function bind(value, name, ev, idx, url) {
    if (value !== null && typeof value === 'object' && !Array.isArray(value) && ('$cookie' in value || '$storage' in value)) {
      const b = '$cookie' in value ? { cookie: value['$cookie'] } : { storage: value['$storage'] };
      if (typeof value.prefix === 'string') b.prefix = value.prefix;
      return b;
    }
    if (typeof value !== 'boolean') {
      for (let i = idx - 1; i >= 0; i--) {
        const e = events[i];
        if (e.kind === 'input' && typedAsSent(e, value)) {
          const opt = optionFrom(String(value), e, idx);
          addParam(e.field, typeof value === 'number' ? 'number' : 'string');
          return opt ? { param: e.field, option: opt } : { param: e.field };
        }
      }
    }
    // The value of a box the person checked under this name is their choice, not something the page said.
    if (typeof value === 'string' && name != null &&
        events.some((e, i) => i < idx && e.kind === 'input' && e.field === name && e.value === true)) return { const: value };
    if (typeof value === 'string' && value.length > 0) {
      const sig = signEvent(value, idx);
      if (sig) return signBinding(sig, name, ev, idx, value);
    }
    if (typeof value === 'string' || typeof value === 'number') {
      const s = String(value);
      if (s.length >= 4) {
        const f = findFrom(s, idx);
        if (f) return f;
        if (typeof value === 'string' && name != null && isCredential(name)) {
          const split = schemeSplit(value);
          if (split) {
            const f = findFrom(split.token, idx);
            if (f) { f.prefix = split.prefix; return f; }
          }
        }
      } else {
        const f = findFromKeyed(name, value, idx, url);
        if (f) return f;
      }
    }
    if (typeof ev.t === 'number') {
      const n = numeric(value);
      if (n !== null) {
        if (Math.abs(n - ev.t / 1000) <= 300) return { now: 's' };
        if (Math.abs(n - ev.t) <= 300000) return { now: 'ms' };
      }
    }
    if (typeof value === 'string' && UUID_RE.test(value)) return { uuid: true };
    if (name != null && isCredential(name)) {
      errors.push({ step: ev.id, field: name,
        reason: 'a constant value in ' + name + ' looks like a credential, so its provenance was missed' });
      return { const: value };
    }
    return { const: value };
  }

  function bindStep(value, name, ev, idx, url) {
    const b = bind(value, name, ev, idx, url);
    const from = b && b.option ? b.option : b;
    if (from && from.from != null) {
      const j = idToIdx.get(from.from);
      if (j !== undefined) {
        if (landings.has(j)) from.from = events[landings.get(j)].id;
        else {
          buildStep(j);
          if (b.around && events[j].via === 'document' && events[j].method === 'GET' && Number.isInteger(value) &&
              /\w$/.test(b.around.before) && /^\w/.test(b.around.after)) {
            const lookup = pageID(steps.get(j), name, value, j);
            if (lookup) {
              buildStep(idToIdx.get(lookup.from));
              return lookup;
            }
          }
        }
      }
    }
    return b;
  }

  function bindTree(v, name, ev, idx) {
    if (Array.isArray(v)) return v.map(x => bindTree(x, name, ev, idx));
    if (v !== null && typeof v === 'object') {
      const keys = Object.keys(v);
      // A cookie marker is exactly one key: a body object holding a key named $cookie is data.
      if (keys.length === 1 && (keys[0] === '$cookie' || keys[0] === '$storage') && typeof v[keys[0]] === 'string') return bindStep(v, name, ev, idx);
      // A JSON Patch (RFC 6902) value is keyed by its path's last segment, unescaped: /version finds
      // the leaf named version, and only from the resource the patch is sent to.
      const leaf = v.value === null || typeof v.value !== 'object';
      const patchKey = typeof v.op === 'string' && typeof v.path === 'string' && 'value' in v && leaf
        ? v.path.split('/').pop().replace(/~1/g, '/').replace(/~0/g, '~') : null;
      const out = {};
      for (const k of Object.keys(v)) {
        if (k === 'value' && patchKey !== null) out[k] = bindStep(v[k], patchKey, ev, idx, ev.url);
        else out[k] = bindTree(v[k], k, ev, idx);
      }
      return out;
    }
    return bindStep(v, name, ev, idx);
  }

  function bindBody(body, ev, idx) {
    if (body.type === 'form') {
      const pairs = [];
      for (const [name, value] of body.pairs) {
        if (value !== null && typeof value === 'object' && value.file === true) {
          errors.push({ step: ev.id, field: name, reason: 'a file part is not compiled' });
          continue;
        }
        pairs.push([name, bindStep(value, name, ev, idx)]);
      }
      return body.multipart ? { type: 'form', multipart: true, pairs } : { type: 'form', pairs };
    }
    if (body.type === 'text') {
      let parsed = null;
      try { parsed = JSON.parse(body.value); } catch (err) {}
      if (parsed !== null && typeof parsed === 'object')
        return { type: 'text', value: bindTree(parsed, null, ev, idx) };
      return { type: 'text', value: bindStep(body.value, null, ev, idx) };
    }
    return { type: 'json', value: bindTree(body.value, null, ev, idx) };
  }

  function expectOf(ev) {
    const s = typeof ev.status === 'number' ? ev.status : 200;
    const status = s >= 200 && s <= 299 ? [200, 299] : s >= 300 && s <= 399 ? [300, 399] : [s, s];
    let keys = [];
    if (typeof ev.response === 'string') {
      try {
        const j = JSON.parse(ev.response);
        if (j !== null && typeof j === 'object' && !Array.isArray(j)) keys = Object.keys(j);
      } catch (err) {}
    }
    return { status, keys };
  }

  // Protocol headers describe the request itself, not the app's state, so their value is always a constant.
  const PROTOCOL_HEADERS = ['content-type', 'accept', 'accept-language', 'x-requested-with'];
  // Only real top-level types: a value like orders/7311 is the app's state, not a media type.
  const MEDIA_TYPE_RE = /^(application|text|image|audio|video|multipart|font|model|message)\/[a-z0-9!#$&^_.+-]+(\s*;\s*[a-z0-9_.+-]+=("[^"]*"|[a-z0-9_.+-]+))*$/i;
  function isProtocolHeader(name, value) {
    return PROTOCOL_HEADERS.includes(String(name).toLowerCase()) ||
      (typeof value === 'string' && MEDIA_TYPE_RE.test(value.trim()));
  }

  // A path segment is only searched when it is shaped like an id, so ordinary words stay strings.
  function idShaped(s) {
    return /^\d+$/.test(s) || UUID_RE.test(s) || (/^[A-Za-z0-9_-]{8,}$/.test(s) && /\d/.test(s));
  }

  function buildStep(idx) {
    if (steps.has(idx)) return;
    const ev = events[idx];
    const st = {
      id: ev.id,
      kind: ev.method === 'GET' ? 'source' : 'write',
      via: ev.via,
      method: ev.method,
      url: { path: [], query: [] },
      headers: [],
      body: null,
      expect: expectOf(ev)
    };
    if (landedForms.has(idx)) {
      st.follow = true;
      st.landing = urlPath(events[landedForms.get(idx)].url);
    }
    if (typeof ev.page === 'string' && ev.page !== '') st.page = ev.page;
    // A sibling host's API (api.example.com) is called from the page as the page called it, CORS and all.
    const at = originOfUrl(ev.url);
    if (at !== null && at !== capture.origin) {
      st.origin = at;
      st.credentials = ev.credentials === 'include' ? 'include' : 'same-origin';
    }
    steps.set(idx, st);
    const segs = urlPath(ev.url).split('/');
    for (let i = 0; i < segs.length; i++) {
      const seg = segs[i];
      if (seg === '' && i === 0) continue;
      if (idShaped(seg)) {
        const b = bindStep(seg, null, ev, idx);
        st.url.path.push(b && 'const' in b ? seg : b);
      } else st.url.path.push(seg);
    }
    for (const [qname, qval] of urlQuery(ev.url)) st.url.query.push([qname, bindStep(qval, qname, ev, idx)]);
    for (const hname of Object.keys(ev.headers || {})) {
      const hv = ev.headers[hname];
      if (typeof hv === 'string' && isProtocolHeader(hname, hv)) st.headers.push([hname, { const: hv }]);
      else st.headers.push([hname, bindStep(hv, hname, ev, idx)]);
    }
    if (ev.body) st.body = bindBody(ev.body, ev, idx);
  }

  for (let i = 0; i < events.length; i++) {
    const e = events[i];
    if (e.kind === 'request' && e.method !== 'GET' && !isNoise(e)) buildStep(i);
  }

  // The page may transform a typed value before sending it (uppercasing, collapsing spaces): nothing
  // matched, so it became a const and every later run would silently send the old value. Refuse instead.
  function normalize(v) { return String(v).trim().toLowerCase().replace(/\s+/g, ' '); }
  const typedValues = [];
  for (const e of events)
    if (e.kind === 'input' && typeof e.value !== 'boolean') {
      const n = normalize(e.value);
      if (n.length >= 3) typedValues.push({ field: e.field, norm: n });
    }
  function auditLeaf(b, name, ev) {
    if (b === null || typeof b !== 'object' || !('const' in b) || name == null || typeof b.const !== 'string') return;
    const n = normalize(b.const);
    if (n.length < 3) return;
    if (typedValues.some(t => t.norm === n))
      errors.push({ step: ev.id, field: name,
        reason: 'a constant in ' + name + ' equals a value the person typed that the page transformed, so it can never be a param' });
  }
  function isBinding(v) {
    if (v === null || typeof v !== 'object' || Array.isArray(v)) return false;
    const keys = Object.keys(v);
    if (keys.length === 2 && (keys[0] === 'cookie' || keys[0] === 'storage') && keys[1] === 'prefix')
      return typeof v[keys[0]] === 'string' && typeof v.prefix === 'string';
    if (keys[0] === 'from' && typeof v.from === 'string' && ['json', 'html', 'around', 'header'].includes(keys[1]))
      return keys.length === 2 || (keys.length === 3 && keys[2] === 'prefix' && typeof v.prefix === 'string');
    return (keys.length === 2 && keys[0] === 'param' && typeof v.param === 'string'
      && typeof v.option === 'object' && v.option !== null && 'from' in v.option && 'select' in v.option)
      || (keys.length === 1 && ((keys[0] === 'const') || (keys[0] === 'param' && typeof v.param === 'string') ||
      (keys[0] === 'cookie' && typeof v.cookie === 'string') || (keys[0] === 'storage' && typeof v.storage === 'string') ||
      (keys[0] === 'from' && typeof v.from === 'string') ||
      (keys[0] === 'sign' && typeof v.sign === 'object') || (keys[0] === 'now' && (v.now === 's' || v.now === 'ms')) ||
      (keys[0] === 'uuid' && v.uuid === true)));
  }
  function auditNode(v, name, ev) {
    if (v !== null && typeof v === 'object' && !Array.isArray(v) && !isBinding(v)) {
      for (const k of Object.keys(v)) auditNode(v[k], k, ev);
      return;
    }
    auditLeaf(v, name, ev);
  }
  for (const st of steps.values()) {
    if (st.kind !== 'write') continue;
    for (const [name, b] of st.url.query) auditNode(b, name, st);
    for (const [name, b] of st.headers) auditNode(b, name, st);
    for (const seg of st.url.path) auditLeaf(seg, null, st);
    if (st.body) {
      if (st.body.type === 'form') { for (const [name, b] of st.body.pairs) auditNode(b, name, st); }
      else auditNode(st.body.value, null, st);
    }
  }

  // Agents try things that fail first: a write the site refused at capture that no step takes a value
  // from was a try given up on, not part of the errand; the sources only that try needed go with it.
  function fromRefs(node, out) {
    if (Array.isArray(node)) { node.forEach(x => fromRefs(x, out)); return; }
    if (node !== null && typeof node === 'object') {
      if (typeof node.from === 'string') out.add(node.from);
      else for (const k of Object.keys(node)) fromRefs(node[k], out);
    }
  }
  function refsOfSteps() {
    const refs = new Set();
    for (const st of steps.values()) fromRefs(st, refs);
    return refs;
  }
  function dropStep(idx) {
    const id = steps.get(idx).id;
    steps.delete(idx);
    for (let i = errors.length - 1; i >= 0; i--)
      if (errors[i].step === id) errors.splice(i, 1);
  }
  let refs = refsOfSteps();
  for (const [idx, st] of [...steps]) {
    const s = events[idx].status;
    if (st.kind === 'write' && typeof s === 'number' && s >= 400 && !refs.has(st.id)) dropStep(idx);
  }
  // A form turned away lands back on its own page (a sign-in sent back to /login), and the person sends
  // the same form again: the first one was a try, though every answer was a redirect.
  const fieldsOf = st => st.body && st.body.type === 'form' ? st.body.pairs.map(p => p[0]).sort().join('\n') : null;
  refs = refsOfSteps();
  for (const [idx, st] of [...steps]) {
    if (st.kind !== 'write' || st.via !== 'form' || !st.landing || st.landing !== st.page || refs.has(st.id)) continue;
    const again = [...steps].some(([j, o]) => j > idx && o.kind === 'write' && o.via === 'form' &&
      urlPath(events[j].url) === urlPath(events[idx].url) && fieldsOf(o) === fieldsOf(st));
    if (again) dropStep(idx);
  }
  refs = refsOfSteps();
  for (const [idx, st] of [...steps])
    if (st.kind === 'source' && !refs.has(st.id)) dropStep(idx);
  // The daemon watched the store's cookies across a document (never their values): a document that set
  // one before a write rotated the session there, and the write only works with the new one. The page
  // stays as a source even when nothing takes a value from it: its fetch sets the cookie again at run time.
  const rotated = new Set();
  for (let i = 0; i < events.length; i++) {
    const e = events[i];
    if (e.kind !== 'request' || e.via !== 'document' || landings.has(i)) continue;
    if (!Array.isArray(e.setCookies) || e.setCookies.length === 0) continue;
    for (let j = i + 1; j < events.length; j++) {
      const w = events[j];
      if (w.kind === 'request' && w.method !== 'GET') { rotated.add(i); break; }
    }
  }
  for (const i of rotated) buildStep(i);
  // The page stored a value from an answer (a sign-in's token into a cookie or localStorage): the run
  // stores it again after that step, or a compiled sign-in would leave the browser signed out.
  for (const e of events) {
    if (e.kind !== 'set' || typeof e.from !== 'string' || !Array.isArray(e.json)) continue;
    const j = idToIdx.get(e.from);
    if (j === undefined || isNoise(events[j]) || !(events[j].status < 400)) continue;
    buildStep(j);
    const st = steps.get(j);
    const set = { store: e.store === 'storage' ? 'storage' : 'cookie', name: String(e.name), value: { from: e.from, json: e.json } };
    if (e.encode === 'uri') set.encode = 'uri';
    if (set.store === 'cookie') {
      set.attrs = Array.isArray(e.attrs) ? e.attrs.map(String) : [];
      if (typeof e.maxAge === 'number' && Number.isFinite(e.maxAge)) set.maxAge = e.maxAge;
    }
    (st.sets = st.sets || []).push(set);
  }
  // A form is posted from its page, and a server may hold state the page's GET set up (a Spring form's
  // session attributes): the page the form was on stays as a source. A page that was an earlier form's
  // landing is fetched by that form's step already.
  for (const [idx, st] of [...steps]) {
    if (st.kind !== 'write' || st.via !== 'form' || !st.page) continue;
    for (let j = idx - 1; j >= 0; j--) {
      const e = events[j];
      if (e.kind !== 'request' || e.via !== 'document') continue;
      if (urlPath(e.url) === st.page && originOfUrl(e.url) === capture.origin && !landings.has(j)) buildStep(j);
      break;
    }
  }
  // Values were typed, yet no recorded request carries any of them and no write takes a param: the
  // errand's own request was not seen, and what was is something else the page sent.
  const typed = events.filter(e => e.kind === 'input' && typeof e.value === 'string' && e.value.length >= 3);
  if (errors.length === 0 && typed.length && ![...steps.values()].some(st => st.kind === 'write' && /"param":/.test(JSON.stringify(st)))) {
    const sentAnywhere = typed.some(t => events.some(e => e.kind === 'request' &&
      [e.url, JSON.stringify(e.body)].some(h => typeof h === 'string' && (h.includes(t.value) || h.includes(encodeURIComponent(t.value))))));
    if (!sentAnywhere)
      errors.push({ step: '', field: typed[0].field, reason: 'values were typed (' + [...new Set(typed.map(t => t.field))].join(', ') +
        ') but no recorded request sent any of them: the errand\'s write was not seen, so this would be a program of something else' });
  }
  const ordered = [...steps.keys()].sort((a, b) => a - b).map(i => steps.get(i));
  const used = new Set(JSON.stringify(ordered).match(/"param":"[^"]*"/g) || []);
  const kept = params.filter(p => used.has(JSON.stringify({ param: p.name }).slice(1, -1)));  // a dropped try's params go with it
  return errors.length ? { ok: false, errors } : { ok: true, program: { site: capture.site, origin: capture.origin, params: kept, steps: ordered } };
}
"""#