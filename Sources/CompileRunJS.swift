// The runtime of docs/compile/SPEC.md: `run SITE NAME` executes a compiled program (CompileJS.swift's
// output) in the isolated world of a scratch tab on the site's origin, so every fetch, cookie read,
// DOM parse and crypto call is the page's own and stays same-origin. Plain JavaScript, like compileJS.
let runJS = #"""
async function runProgram(program, params, commit) {
  const answers = new Map();
  const steps = [];
  let wrote = false;   // a write was sent: never replay the recording after this
  let unsent = false;  // resolving a write of a dry run: a `from` on a write that was not sent stays a binding
  const KEYS = ['param', 'const', 'cookie', 'storage', 'from', 'now', 'uuid', 'sign'];
  // Keys of a binding may arrive in any order (the program crosses Swift's JSON), so test the key set.
  // The shapes are exact: a site's own body object may well have a key named from or param.
  const prim = v => v === null || typeof v !== 'object';
  const isBinding = b => {
    if (b === null || typeof b !== 'object' || Array.isArray(b)) return false;
    const keys = Object.keys(b).sort().join(',');
    return (keys === 'param' && typeof b.param === 'string') || isOption(b) || (keys === 'const' && prim(b.const))
      || ((keys === 'cookie' || (keys === 'cookie,prefix' && typeof b.prefix === 'string')) && typeof b.cookie === 'string')
      || ((keys === 'storage' || (keys === 'prefix,storage' && typeof b.prefix === 'string')) && typeof b.storage === 'string') || (keys === 'now' && (b.now === 's' || b.now === 'ms'))
      || (keys === 'uuid' && b.uuid === true) || (keys === 'sign' && prim(b.sign) === false)
      || (['around,from', 'from,json', 'from,html', 'from,header'].includes(keys) && typeof b.from === 'string')
      || (['around,from,prefix', 'from,json,prefix', 'from,html,prefix', 'from,header,prefix'].includes(keys)
          && typeof b.from === 'string' && typeof b.prefix === 'string');
  };
  const str = v => typeof v === 'string' ? v : JSON.stringify(v);
  // The option binding's keys may arrive in any order (the program crosses Swift's JSON), so sort them.
  const isOption = b => {
    const keys = Object.keys(b).sort().join(',');
    return keys === 'option,param' && typeof b.param === 'string'
      && b.option !== null && typeof b.option === 'object' && 'from' in b.option && 'select' in b.option;
  };

  // A session the program needs is gone. Healing would record the errand signed out and save that
  // program over this one, and every run after the next sign-in would then act as a guest.
  function signedOut(message) {
    const error = new Error(message);
    error.signedOut = true;
    return error;
  }

  function cookieValue(name) {
    for (const part of document.cookie.split(';')) {
      const i = part.indexOf('=');
      if (part.slice(0, i).trim() === name) return part.slice(i + 1).trim();
    }
    throw signedOut('cookie ' + name + ' is missing: the site has signed you out (sign in again)');
  }

  function fromValue(binding) {
    const answer = answers.get(binding.from);
    if (answer === undefined) {
      if (unsent) return binding;
      throw new Error('step ' + binding.from + "'s answer is missing");
    }
    if ('json' in binding) {
      let node = answer.json;
      for (const seg of binding.json) {
        if (node === null || typeof node !== 'object' || !(seg in node))
          throw new Error('step ' + binding.from + "'s answer has no " + binding.json.join('.'));
        node = node[seg];
      }
      return node;
    }
    if ('html' in binding) {
      const doc = new DOMParser().parseFromString(answer.text, 'text/html');
      const el = doc.querySelector(binding.html.tag + '[name="' + binding.html.name + '"]');
      const value = el ? (binding.html.tag === 'meta' ? el.getAttribute('content') : el.value) : null;
      if (value === null) throw new Error('step ' + binding.from + "'s answer has no " + binding.html.name);
      return value;
    }
    if ('header' in binding) {
      const headers = answer.headers || {};
      if (!(binding.header in headers))
        throw new Error('step ' + binding.from + "'s answer has no " + binding.header + ' response header');
      return headers[binding.header];
    }
    const start = answer.text.indexOf(binding.around.before);
    const end = start < 0 ? -1 : answer.text.indexOf(binding.around.after, start + binding.around.before.length);
    if (start < 0 || end < 0) throw new Error('step ' + binding.from + "'s answer has no value around that text");
    return answer.text.slice(start + binding.around.before.length, end);
  }

  // A select's options show names but hold ids: the caller's value is the label, so send the option's
  // value. A caller who passes the id still works.
  function optionValue(binding, value) {
    const answer = answers.get(binding.from);
    if (answer === undefined) {
      if (unsent) return null;
      throw new Error('step ' + binding.from + "'s answer is missing");
    }
    const doc = new DOMParser().parseFromString(answer.text, 'text/html');
    const el = doc.querySelector('select[name="' + binding.select + '"]') || doc.querySelector('select[id="' + binding.select + '"]');
    if (!el) throw new Error('step ' + binding.from + "'s answer has no select named " + binding.select);
    const opts = [...el.querySelectorAll('option')];
    // Capture saw the page after its scripts ran; a fetched page whose script builds the options has none.
    if (opts.length === 0) return value;
    const byLabel = opts.find(o => o.textContent.trim() === value);
    if (byLabel) return byLabel.value;
    const byValue = opts.find(o => o.value === value);
    if (byValue) return byValue.value;
    throw new Error('no option labelled ' + value + ' in select name=' + binding.select);
  }

  async function resolve(b) {
    if (!isBinding(b)) return b;
    if ('param' in b) {
      if (!(b.param in params)) throw new Error('param ' + b.param + ' is missing');
      if (isOption(b)) {
        const resolved = optionValue(b.option, params[b.param]);
        return resolved === null ? b : resolved;
      }
      return params[b.param];
    }
    if ('const' in b) return b.const;
    if ('uuid' in b) return crypto.randomUUID();
    if ('now' in b) return b.now === 's' ? Math.floor(Date.now() / 1000) : Date.now();
    if ('cookie' in b) return (b.prefix || '') + cookieValue(b.cookie);
    if ('storage' in b) {
      const value = localStorage.getItem(b.storage);
      if (value === null) throw signedOut('item ' + b.storage + ' is missing from the site\'s storage: the site has signed you out (sign in again)');
      return (b.prefix || '') + value;
    }
    if ('from' in b) {
      const value = fromValue(b);
      // A dry run of a write may leave a binding in place; only a resolved value takes the prefix.
      return isBinding(value) || !b.prefix ? value : b.prefix + value;
    }
    throw new Error('unknown binding');
  }

  async function resolveTree(value) {
    if (isBinding(value)) return resolve(value);
    if (Array.isArray(value)) return Promise.all(value.map(resolveTree));
    if (value !== null && typeof value === 'object') {
      const out = {};
      for (const k of Object.keys(value)) out[k] = await resolveTree(value[k]);
      return out;
    }
    return resolve(value);
  }

  // A sign-in's answer holds its token (and some sites echo the password): those stay in the tab, as
  // does any value the page keeps as a cookie or stored item, which a cookie value never leaves.
  const stored = new Set();
  const SECRET = /token|secret|passw|csrf|xsrf|sessionid|session_id|apikey|api_key|credential|signature|nonce|jwt|^auth$|authorization/i;
  function hidden(node) {
    if (Array.isArray(node)) return node.map(hidden);
    if (typeof node === 'string' && stored.has(node)) return '(hidden)';
    if (node === null || typeof node !== 'object') return node;
    const out = {};
    for (const k of Object.keys(node)) out[k] = SECRET.test(k) && node[k] !== null && typeof node[k] !== 'object' ? '(hidden)' : hidden(node[k]);
    return out;
  }

  // A page a form landed on holds the next form's hidden token: only what a person would read leaves the tab.
  function visibleText(text) {
    if (!/<[a-z!]/i.test(text)) return text;
    if (typeof DOMParser !== 'function') return '';
    const doc = new DOMParser().parseFromString(text, 'text/html');
    doc.querySelectorAll('script, style, template, input, select, textarea, meta').forEach(e => e.remove());
    return (doc.body ? doc.body.textContent : '').replace(/\s+/g, ' ').trim();
  }

  async function scriptKey(k) {
    const script = await fetch(program.origin + k.script, {credentials: 'include'});
    const text = await script.text();
    const start = text.indexOf(k.before);
    const end = start < 0 ? -1 : text.indexOf(k.after, start + k.before.length);
    if (start < 0 || end < 0) throw new Error('the signing key is no longer in that script');
    return text.slice(start + k.before.length, end);
  }

  async function signValue(recipe, ctx) {
    if (recipe.algorithm !== 'HMAC-SHA-256') throw new Error('step ' + ctx.id + ': only HMAC-SHA-256 signatures are supported');
    const keyText = 'from' in recipe.key ? fromValue(recipe.key) : await scriptKey(recipe.key);
    let data = '';
    for (const part of recipe.data) {
      if ('text' in part) data += part.text;
      else if (part.ref === 'method') data += ctx.method;
      else if (part.ref === 'path') data += ctx.path;
      else if (part.ref === 'body') data += ctx.body ?? '';
      else if (part.ref === 'header') data += ctx.headers[part.name] ?? '';
    }
    const key = await crypto.subtle.importKey('raw', new TextEncoder().encode(keyText),
      {name: 'HMAC', hash: 'SHA-256'}, false, ['sign']);
    const signature = await crypto.subtle.sign('HMAC', key, new TextEncoder().encode(data));
    return [...new Uint8Array(signature)].map(x => x.toString(16).padStart(2, '0')).join('');
  }

  async function build(step) {
    const parts = [];
    for (const part of step.url.path) parts.push(typeof part === 'string' ? part : String(await resolve(part)));
    const path = '/' + parts.join('/');
    const query = new URLSearchParams();
    for (const [name, b] of step.url.query) query.append(name, str(await resolve(b)));
    const headers = {};
    let sign = null;
    for (const [name, b] of step.headers) {
      if (isBinding(b) && 'sign' in b) { sign = {name, recipe: b.sign}; continue; }
      headers[name] = str(await resolve(b));
    }
    let body = null;
    if (step.body) {
      const value = step.body.value;
      const tree = Array.isArray(value) || (value !== null && typeof value === 'object');
      if (step.body.type === 'form' && step.body.multipart) {
        // No Content-Type: the browser sets it with the FormData boundary.
        const pairs = new FormData();
        for (const [name, b] of step.body.pairs) pairs.append(name, str(await resolve(b)));
        body = pairs;
      } else if (step.body.type === 'form') {
        const pairs = new URLSearchParams();
        // A browser posts a form's line breaks as CRLF, whatever the field held.
        const value = v => step.via === 'form' ? v.replace(/\r?\n/g, '\r\n') : v;
        for (const [name, b] of step.body.pairs) pairs.append(name, value(str(await resolve(b))));
        body = pairs.toString();
        if (!Object.keys(headers).some(h => h.toLowerCase() === 'content-type'))
          headers['Content-Type'] = 'application/x-www-form-urlencoded';
      } else if (step.body.type !== 'text' || tree) body = JSON.stringify(await resolveTree(value));
      else body = str(await resolve(value));
    }
    if (sign) headers[sign.name] = await signValue(sign.recipe, {id: step.id, method: step.method, path, body, headers});
    return {url: (step.origin || program.origin) + path + (query.toString() ? '?' + query.toString() : ''), path, method: step.method, headers, body};
  }

  async function send(step) {
    const request = await build(step);
    if (step.kind === 'write') wrote = true;
    const init = {method: request.method, headers: request.headers, credentials: step.credentials || 'include',
                redirect: step.follow ? 'follow' : 'manual'};
    // A site checks the Referer a form post came from; the scratch tab sits on the origin, not that page,
    // so the fetch names the page the request was sent from (same origin, so the browser accepts it).
    if (typeof step.page === 'string' && step.page !== '') init.referrer = program.origin + step.page;
    if (request.body !== null) init.body = request.body;
    const response = await fetch(request.url, init);
    const status = response.type === 'opaqueredirect' ? 302 : response.status;
    const text = response.type === 'opaqueredirect' ? '' : await response.text();
    let json = null;
    try { json = JSON.parse(text); } catch {}
    const headers = {};
    for (const [k, v] of response.headers) {
      const name = k.toLowerCase();
      if (name !== 'set-cookie') headers[name] = v;
    }
    answers.set(step.id, {status, text, json, headers});
    // A form that lands elsewhere than it did when recorded was turned away (a sign-in sent back to its
    // form) even though every answer was a 200. Segments shaped like ids may differ.
    if (step.landing && response.url) {
      const got = new URL(response.url).pathname.split('/'), want = step.landing.split('/');
      const id = s => /^\d+$/.test(s) || /^[A-Za-z0-9_-]{8,}$/.test(s) && /\d/.test(s);
      if (got.length !== want.length || got.some((s, i) => s !== want[i] && !(id(s) && id(want[i]))))
        throw new Error('step ' + step.id + ' (' + step.method + ' ' + request.path + ') landed on ' + got.join('/') +
          ', not ' + step.landing + ' as when it was recorded');
    }
    const [lo, hi] = step.expect && step.expect.status ? step.expect.status : [200, 299];
    const passed = step.via === 'form' || step.follow ? status >= 200 && status <= 399 : status >= lo && status <= hi;
    if (!passed) throw new Error('step ' + step.id + ' (' + step.method + ' ' + request.path + '): HTTP ' + status + ', expected ' + lo + '–' + hi);
    if (json !== null && typeof json === 'object' && !Array.isArray(json))
      for (const key of (step.expect && step.expect.keys) || []) if (!(key in json))
        throw new Error('step ' + step.id + ' (' + step.method + ' ' + request.path + '): answer lacks ' + key);
    steps.push({id: step.id, kind: step.kind, method: step.method, path: request.path, status});
    // What the page stored from this answer, stored again; the value never leaves the page.
    for (const set of step.sets || []) {
      const value = fromValue(set.value);
      const raw = typeof value === 'string' ? value : JSON.stringify(value);
      stored.add(raw);
      const text = set.encode === 'uri' ? encodeURIComponent(raw) : raw;
      if (set.store === 'storage') localStorage.setItem(set.name, text);
      else document.cookie = [set.name + '=' + text, ...(set.attrs || []),
        ...(typeof set.maxAge === 'number' ? ['max-age=' + set.maxAge] : [])].join('; ');
    }
  }

  function describe(b) {
    if ('param' in b) return 'param ' + b.param + ' = ' + str(params[b.param]);
    if ('const' in b) return 'const';
    return KEYS.find(k => k in b);
  }
  function walk(node, prefix, fields) {
    if (isBinding(node)) { fields[prefix] = describe(node); return; }
    if (Array.isArray(node)) { node.forEach((x, i) => walk(x, prefix + '.' + i, fields)); return; }
    if (node !== null && typeof node === 'object') {
      for (const k of Object.keys(node)) walk(node[k], prefix + '.' + k, fields);
    }
  }
  function preview(step) {
    const fields = {};
    for (const [name, b] of step.url.query) if (isBinding(b)) fields['query.' + name] = describe(b);
    for (const [name, b] of step.headers) if (isBinding(b)) fields['header.' + name] = describe(b);
    step.url.path.forEach((p, i) => { if (isBinding(p)) fields['path.' + i] = describe(p); });
    if (step.body) {
      if (step.body.type === 'form') {
        for (const [name, b] of step.body.pairs) if (isBinding(b)) fields['body.' + name] = describe(b);
      } else walk(step.body.value, 'body', fields);
    }
    return {id: step.id, kind: step.kind, method: step.method,
            path: '/' + step.url.path.map(p => typeof p === 'string' ? p : '{}').join('/'), fields};
  }

  try {
    for (const step of program.steps) {
      // A dry run still resolves a write's bindings, so a token gone from the page fails it; only a value
      // that needs an unsent write's answer is left as its binding.
      if (step.kind === 'write' && !commit) {
        unsent = true;
        await build(step);
        unsent = false;
        steps.push(preview(step));
        continue;
      }
      await send(step);
    }
  } catch (error) {
    return {ok: false, error: String(error && error.message || error), signedOut: !!(error && error.signedOut), sent: commit, wrote, steps};
  }
  if (!commit) return {ok: true, sent: false, wrote, steps};
  const writes = program.steps.filter(s => s.kind === 'write');
  const last = answers.get(writes[writes.length - 1].id);
  return {ok: true, sent: true, wrote, steps, result: last.json !== null ? hidden(last.json) : visibleText(last.text).slice(0, 2000)};
}
"""#