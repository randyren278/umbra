// The recording half of docs/compile/SPEC.md's capture: page-world instrumentation for a tab under
// `compile start`. It records the page's own requests (fetch, XHR, form submits, the documents and
// same-origin scripts the page loads), the values Umbra typed or selected, and the page's WebCrypto
// calls, in the capture format bench/compile/test_compiler.mjs documents. Cookie values never leave
// the page: any header value, form value or JSON leaf equal to one (8 characters or more) is replaced
// with {$cookie: NAME}, and a Cookie header is dropped. The script stays installed; without the
// message handler it does nothing.
let captureJS = #"""
(() => {
  const handler = window.webkit?.messageHandlers?.umbraCompile;
  if (!handler || window.__umbraCompiling) return;
  Object.defineProperty(window, '__umbraCompiling', {value: true});
  const post = event => { try { handler.postMessage({t: Date.now(), ...event}); } catch {} };
  const origin = location.origin;
  const fetch0 = window.fetch;
  let count = 0;
  const nextId = () => Math.random().toString(36).slice(2) + 'q' + (++count);

  const cookieMap = () => {
    const cookies = new Map();
    for (const part of document.cookie.split(';')) {
      const i = part.indexOf('=');
      const name = part.slice(0, i).trim(), value = i < 0 ? '' : part.slice(i + 1).trim();
      if (value.length >= 8) cookies.set(value, name);
    }
    return cookies;
  };
  const scrub = (value, cookies) => {
    if (typeof value === 'string') { const name = cookies.get(value); return name === undefined ? value : {$cookie: name}; }
    if (Array.isArray(value)) return value.map(x => scrub(x, cookies));
    if (value !== null && typeof value === 'object') {
      const out = {};
      for (const k of Object.keys(value)) out[k] = scrub(value[k], cookies);
      return out;
    }
    return value;
  };
  const hasCookie = (value, cookies) => {
    if (typeof value === 'string') return cookies.has(value);
    if (Array.isArray(value)) return value.some(x => hasCookie(x, cookies));
    if (value !== null && typeof value === 'object') return Object.keys(value).some(k => hasCookie(value[k], cookies));
    return false;
  };

  const typed = new Map();
  const remember = e => { if (e.target instanceof Element) typed.set(e.target, true); };
  document.addEventListener('input', remember, true);
  document.addEventListener('change', remember, true);
  // The typed events carry the request's own t, so a stable sort by t keeps them before the request.
  const flushTyped = t => {
    for (const el of typed.keys()) {
      try {
        if (el.type === 'radio' && !el.checked) continue;
        const field = el.name || el.id || el.getAttribute('aria-label') || '';
        const ev = {kind: 'input', field, value: el.type === 'checkbox' ? el.checked : el.value, t};
        if (el.tagName === 'SELECT') ev.label = (el.selectedOptions[0] ? el.selectedOptions[0].textContent : '').trim();
        post(ev);
      } catch {}
    }
    typed.clear();
  };

  const headersOf = h => {
    const out = {};
    if (h instanceof Headers) for (const [k, v] of h) out[k] = v;
    else if (Array.isArray(h)) for (const [k, v] of h) out[String(k)] = String(v);
    else if (h && typeof h === 'object') for (const k of Object.keys(h)) out[k] = String(h[k]);
    return out;
  };
  // Response headers as recorded, lowercased; set-cookie never leaves the page (AGENTS.md rule 6).
  const respHeaders = pairs => {
    const out = {};
    for (const [k, v] of pairs) {
      const name = String(k).toLowerCase();
      if (name !== 'set-cookie') out[name] = String(v);
    }
    return out;
  };
  const bodyOf = body => {
    if (body instanceof URLSearchParams) {
      const pairs = [];
      for (const [name, value] of body) pairs.push([name, value]);
      return {type: 'form', pairs};
    }
    if (body instanceof FormData) {
      // A part whose content is not text (a file) is named and marked, never recorded.
      const pairs = [];
      for (const [name, value] of body) pairs.push([name, typeof value === 'string' ? value : {file: true}]);
      return {type: 'form', multipart: true, pairs};
    }
    return typeof body === 'string' ? {type: 'text', value: body} : null;
  };
  // One request's parts as recorded: a JSON body keeps its cookies replaced, the Cookie header is dropped.
  const describe = (method, url, headers, body, cookies) => {
    if (body && body.type === 'text') {
      let parsed = null;
      try { parsed = JSON.parse(body.value); } catch {}
      if (parsed !== null && typeof parsed === 'object' && hasCookie(parsed, cookies)) body = {type: 'json', value: scrub(parsed, cookies)};
    }
    const clean = {};
    for (const k of Object.keys(headers)) if (k.toLowerCase() !== 'cookie') clean[k] = scrub(headers[k], cookies);
    if (body && body.type === 'form') body.pairs = body.pairs.map(([name, value]) => [name, scrub(value, cookies)]);
    return {method, url, headers: clean, body, page: location.pathname};
  };

  if (fetch0) window.fetch = function (input, init) {
    let url = null;
    try {
      const abs = new URL(input instanceof Request ? input.url : input, location.href);
      if (abs.origin === origin) url = abs.href;
    } catch {}
    if (url === null) return fetch0.apply(this, arguments);
    try {
      const t0 = Date.now(), id = nextId();
      const method = String(init?.method || (input instanceof Request ? input.method : 'GET')).toUpperCase();
      const prepared = describe(method, url, headersOf(init?.headers), bodyOf(init?.body), cookieMap());
      flushTyped(t0);
      return fetch0.apply(this, arguments).then(response => {
        response.clone().text().then(text => post({kind: 'request', id, via: 'fetch', status: response.status,
          response: text.slice(0, 262144), responseHeaders: respHeaders(response.headers), t: t0, ...prepared})).catch(() => {});
        return response;
      });
    } catch { return fetch0.apply(this, arguments); }
  };

  const XHR = XMLHttpRequest.prototype, open0 = XHR.open, send0 = XHR.send, setHeader0 = XHR.setRequestHeader;
  const xhrs = new WeakMap();
  XHR.open = function (method, url) {
    let seen = null;
    try {
      const abs = new URL(url, location.href);
      if (abs.origin === origin) seen = {method: String(method).toUpperCase(), url: abs.href, headers: {}};
    } catch {}
    xhrs.set(this, seen);
    return open0.apply(this, arguments);
  };
  XHR.setRequestHeader = function (name, value) {
    const xhr = xhrs.get(this);
    if (xhr) xhr.headers[String(name)] = String(value);
    return setHeader0.apply(this, arguments);
  };
  XHR.send = function (body) {
    const xhr = xhrs.get(this);
    if (!xhr) return send0.apply(this, arguments);
    try {
      const t0 = Date.now(), id = nextId();
      const prepared = describe(xhr.method, xhr.url, xhr.headers, bodyOf(typeof body === 'string' ? body : null), cookieMap());
      flushTyped(t0);
      this.addEventListener('loadend', () => {
        const pairs = [];
        for (const line of String(this.getAllResponseHeaders() || '').split('\r\n')) {
          const i = line.indexOf(':');
          if (i > 0) pairs.push([line.slice(0, i), line.slice(i + 1)]);
        }
        post({kind: 'request', id, via: 'xhr', status: this.status,
          response: this.responseType === '' || this.responseType === 'text' ? String(this.responseText || '').slice(0, 262144) : null,
          responseHeaders: respHeaders(pairs), t: t0, ...prepared});
      });
    } catch {}
    return send0.apply(this, arguments);
  };

  window.addEventListener('submit', e => {
    const form = e.target;
    if (e.defaultPrevented || !form) return;
    try {
      const url = new URL(form.action || location.href, location.href);
      if (url.origin !== origin) return;
      const cookies = cookieMap();
      const t = Date.now();
      flushTyped(t);
      const pairs = [];
      for (const [name, value] of new FormData(form, e.submitter)) if (typeof value === 'string') pairs.push([name, scrub(value, cookies)]);
      post({kind: 'request', id: nextId(), via: 'form', method: (form.method || 'GET').toUpperCase(), url: url.href,
            headers: {}, body: {type: 'form', pairs}, status: 302, response: null, t, page: location.pathname});
    } catch {}
  });

  const recordPage = () => {
    post({kind: 'request', id: nextId(), via: 'document', method: 'GET', url: location.href, headers: {},
          body: null, status: 200, response: document.documentElement.outerHTML, t: Math.round(performance.timeOrigin),
          page: location.pathname});
    if (!fetch0) return;
    for (const s of document.querySelectorAll('script[src]')) {
      try {
        const url = new URL(s.src, location.href);
        if (url.origin !== origin) continue;
        fetch0.call(window, url.href).then(r => r.text())
          .then(text => post({kind: 'script', url: url.href, text: text.slice(0, 262144)})).catch(() => {});
      } catch {}
    }
  };
  if (document.readyState === 'loading') addEventListener('DOMContentLoaded', recordPage, {once: true});
  else recordPage();

  if (window.crypto?.subtle && typeof SubtleCrypto === 'function') {
    const importKey0 = SubtleCrypto.prototype.importKey, sign0 = SubtleCrypto.prototype.sign;
    const names = new WeakMap();
    let keys = 0;
    const decode = data => {
      if (data instanceof ArrayBuffer) return new TextDecoder().decode(data);
      if (ArrayBuffer.isView(data)) return new TextDecoder().decode(new Uint8Array(data.buffer, data.byteOffset, data.byteLength));
      return '';
    };
    const hex = buffer => [...new Uint8Array(buffer)].map(b => b.toString(16).padStart(2, '0')).join('');
    SubtleCrypto.prototype.importKey = function () {
      const promise = importKey0.apply(this, arguments);
      if (String(arguments[0]).toLowerCase() === 'raw') {
        promise.then(key => {
          const name = 'k' + (++keys);
          names.set(key, name);
          post({kind: 'crypto', op: 'importKey', key: name, bytes: decode(arguments[1])});
        }).catch(() => {});
      }
      return promise;
    };
    SubtleCrypto.prototype.sign = function (algorithm, key, data) {
      const promise = sign0.apply(this, arguments);
      promise.then(signature => {
        const name = names.get(key);
        if (!name) return;
        const hash = key.algorithm?.hash?.name;
        post({kind: 'crypto', op: 'sign', key: name,
              algorithm: key.algorithm?.name === 'HMAC' ? 'HMAC-' + hash : key.algorithm?.name,
              data: decode(data), signature: hex(signature)});
      }).catch(() => {});
      return promise;
    };
  }
})();
"""#