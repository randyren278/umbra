// The recording half of the capture: page-world instrumentation for a tab under
// `compile start`. It records the site's own requests (fetch, XHR, form submits, to the page's origin
// or a sibling host; the documents and same-origin scripts the page loads), the values Umbra typed or
// selected, and the page's WebCrypto calls, in the capture format bench/compile/test_compiler.mjs
// documents. Cookie and localStorage values never leave the page: any header value, form value or JSON
// leaf equal to one (8 characters or more) is replaced with {$cookie: NAME} or {$storage: KEY} (with
// prefix: 'Bearer ' when a header sent it after a scheme), and a Cookie header is dropped. The script
// stays installed; without the message handler it does nothing.
let captureJS = #"""
(() => {
  if (!window.webkit?.messageHandlers?.umbraCompile) return;
  // Installed by an earlier recording on this page: its hooks serve this one too, which still needs the page.
  if (window.__umbraCompiling) return window.__umbraCompiling();
  // Looked up on every post: each `compile start` adds a new handler, and this page keeps its hooks.
  const post = event => { try { window.webkit.messageHandlers.umbraCompile.postMessage({t: Date.now(), ...event}); } catch {} };
  const origin = location.origin;
  // The site's own API often lives on a sibling host (api.example.com for www.example.com): a request to
  // the same registrable domain over the same scheme is the site's; any other host is a third party.
  const siteOf = host => {
    const labels = host.split('.');
    const n = labels.length >= 3 && labels[labels.length - 1].length === 2
      && ['co', 'com', 'org', 'net', 'ac', 'gov', 'edu', 'ne', 'or'].includes(labels[labels.length - 2]) ? 3 : 2;
    return labels.slice(-n).join('.');
  };
  const ours = abs => abs.origin === origin
    || (abs.protocol === location.protocol && !/^[\d.]+$|:/.test(abs.hostname) && siteOf(abs.hostname) === siteOf(location.hostname));
  // A write (or a page read from the cache) is marked when it starts, so `compile stop` waits for it.
  const sent = (id, method) => { if (method !== 'GET') post({kind: 'sent', id}); };
  const fetch0 = window.fetch;
  let count = 0;
  const nextId = () => Math.random().toString(36).slice(2) + 'q' + (++count);

  // Values the page keeps (cookies, then localStorage items: a token an app stored after signing in),
  // each mapped to the marker the recording holds instead of the value.
  const cookieMap = () => {
    const cookies = new Map();
    try {
      for (let i = 0; i < localStorage.length; i++) {
        const key = localStorage.key(i), value = localStorage.getItem(key);
        if (key !== null && typeof value === 'string' && value.length >= 8) cookies.set(value, {$storage: key});
      }
    } catch {}
    for (const part of document.cookie.split(';')) {
      const i = part.indexOf('=');
      const name = part.slice(0, i).trim(), value = i < 0 ? '' : part.slice(i + 1).trim();
      if (value.length >= 8) cookies.set(value, {$cookie: name});
    }
    return cookies;
  };
  const scrub = (value, cookies) => {
    if (typeof value === 'string') { const marker = cookies.get(value); return marker === undefined ? value : {...marker}; }
    if (Array.isArray(value)) return value.map(x => scrub(x, cookies));
    if (value !== null && typeof value === 'object') {
      const out = {};
      for (const k of Object.keys(value)) out[k] = scrub(value[k], cookies);
      return out;
    }
    return value;
  };
  // An Authorization header carries a cookie's token after its scheme ("Bearer <token>").
  const scrubHeader = (value, cookies) => {
    const m = typeof value === 'string' && !cookies.has(value) ? /^([A-Za-z][\w-]*\s+)(\S+)$/.exec(value) : null;
    return m && cookies.has(m[2]) ? {...cookies.get(m[2]), prefix: m[1]} : scrub(value, cookies);
  };
  const hasCookie = (value, cookies) => {
    if (typeof value === 'string') return cookies.has(value);
    if (Array.isArray(value)) return value.some(x => hasCookie(x, cookies));
    if (value !== null && typeof value === 'object') return Object.keys(value).some(k => hasCookie(value[k], cookies));
    return false;
  };

  // What the page stores from an answer (a token a sign-in returns, written to a cookie or localStorage)
  // is part of the errand's effect: a run stores it again. The page finds which answer and JSON path held
  // the value and only that leaves it, never the value. Expiry is kept as a lifetime, never a date.
  const answered = new Map();  // string leaf of a recent JSON answer → {from, json}
  const noteAnswer = (id, text) => {
    let parsed = null;
    try { parsed = JSON.parse(text); } catch {}
    const walk = (node, path) => {
      if (typeof node === 'string') { if (node.length >= 8 && answered.size < 5000) answered.set(node, {from: id, json: path}); }
      else if (node !== null && typeof node === 'object') for (const k of Object.keys(node)) walk(node[k], path.concat(Array.isArray(node) ? Number(k) : k));
    };
    if (parsed !== null && typeof parsed === 'object') walk(parsed, []);
    for (const w of waiting.splice(0)) if (!match(w) && Date.now() - w.at < 5000) waiting.push(w);
  };
  // A cookie library may URL-encode what it stores (an ISO date's colons as %3A).
  const match = w => {
    let decoded = null;
    try { decoded = decodeURIComponent(w.value); } catch {}
    const plain = answered.get(w.value), hit = plain ?? (decoded !== w.value ? answered.get(decoded) : undefined);
    if (hit) post({kind: 'set', store: w.store, name: w.name, from: hit.from, json: hit.json, ...(plain ? {} : {encode: 'uri'}), ...w.extra});
    return hit !== undefined;
  };
  // The page often stores a value before this script has read the answer that held it.
  const waiting = [];
  const stored = (store, name, value, extra) => {
    const w = {store, name, value, extra, at: Date.now()};
    if (!match(w) && waiting.length < 50) waiting.push(w);
  };
  const cookie0 = Object.getOwnPropertyDescriptor(Document.prototype, 'cookie');
  if (cookie0?.set) Object.defineProperty(Document.prototype, 'cookie', {
    configurable: true, enumerable: cookie0.enumerable, get() { return cookie0.get.call(this); },
    set(text) {
      try {
        const [pair, ...rest] = String(text).split(';');
        const i = pair.indexOf('=');
        const attrs = [];
        let maxAge = null;
        for (const a of rest) {
          const [k, ...v] = a.trim().split('=');
          const key = k.toLowerCase(), val = v.join('=');
          if (key === 'max-age') maxAge = Number(val);
          else if (key === 'expires') maxAge = Math.round((Date.parse(val) - Date.now()) / 1000);
          else if (key) attrs.push(a.trim());
        }
        if (i > 0) stored('cookie', pair.slice(0, i).trim(), pair.slice(i + 1).trim(), {attrs, maxAge});
      } catch {}
      return cookie0.set.call(this, text);
    }
  });
  const setItem0 = Storage.prototype.setItem;
  Storage.prototype.setItem = function (key, value) {
    try { if (this === window.localStorage) stored('storage', String(key), String(value), {}); } catch {}
    return setItem0.apply(this, arguments);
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
  // Response headers as recorded, lowercased; set-cookie never leaves the page: a cookie value is never printed, logged or returned.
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
    for (const k of Object.keys(headers)) if (k.toLowerCase() !== 'cookie') clean[k] = scrubHeader(headers[k], cookies);
    if (body && body.type === 'form') body.pairs = body.pairs.map(([name, value]) => [name, scrub(value, cookies)]);
    return {method, url, headers: clean, body, page: location.pathname};
  };

  if (fetch0) window.fetch = function (input, init) {
    let url = null;
    try {
      const abs = new URL(input instanceof Request ? input.url : input, location.href);
      if (ours(abs)) url = abs.href;
    } catch {}
    if (url === null) return fetch0.apply(this, arguments);
    try {
      const t0 = Date.now(), id = nextId();
      const method = String(init?.method || (input instanceof Request ? input.method : 'GET')).toUpperCase();
      const prepared = describe(method, url, headersOf(init?.headers), bodyOf(init?.body), cookieMap());
      prepared.credentials = String(init?.credentials || (input instanceof Request ? input.credentials : 'same-origin'));
      flushTyped(t0);
      sent(id, method);
      return fetch0.apply(this, arguments).then(response => {
        response.clone().text().then(text => {
          noteAnswer(id, text);
          post({kind: 'request', id, via: 'fetch', status: response.status,
                response: text.slice(0, 262144), responseHeaders: respHeaders(response.headers), t: t0, ...prepared});
        }).catch(() => {});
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
      if (ours(abs)) seen = {method: String(method).toUpperCase(), url: abs.href, headers: {}};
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
      const prepared = describe(xhr.method, xhr.url, xhr.headers, bodyOf(body ?? null), cookieMap());
      prepared.credentials = this.withCredentials ? 'include' : 'same-origin';
      flushTyped(t0);
      sent(id, xhr.method);
      this.addEventListener('loadend', () => {
        const pairs = [];
        for (const line of String(this.getAllResponseHeaders() || '').split('\r\n')) {
          const i = line.indexOf(':');
          if (i > 0) pairs.push([line.slice(0, i), line.slice(i + 1)]);
        }
        if (this.responseType === '' || this.responseType === 'text') noteAnswer(id, String(this.responseText || ''));
        else if (this.responseType === 'json' && this.response !== null) noteAnswer(id, JSON.stringify(this.response));
        post({kind: 'request', id, via: 'xhr', status: this.status,
          response: this.responseType === '' || this.responseType === 'text' ? String(this.responseText || '').slice(0, 262144) : null,
          responseHeaders: respHeaders(pairs), t: t0, ...prepared});
      });
    } catch {}
    return send0.apply(this, arguments);
  };

  const recordForm = (form, submitter) => {
    try {
      const url = new URL(form.action || location.href, location.href);
      if (url.origin !== origin) return;
      const cookies = cookieMap();
      const t = Date.now();
      flushTyped(t);
      const pairs = [];
      for (const [name, value] of submitter ? new FormData(form, submitter) : new FormData(form))
        if (typeof value === 'string') pairs.push([name, scrub(value, cookies)]);
      post({kind: 'request', id: nextId(), via: 'form', method: (form.method || 'GET').toUpperCase(), url: url.href,
            headers: {}, body: {type: 'form', pairs}, status: 302, response: null, t, page: location.pathname});
      try { sessionStorage.setItem('__umbraPosted', '1'); } catch {}
    } catch {}
  };
  window.addEventListener('submit', e => {
    if (!e.defaultPrevented && e.target instanceof HTMLFormElement) recordForm(e.target, e.submitter);
  });
  // form.submit() sends without a submit event (a page's script logging in, say).
  const submit0 = HTMLFormElement.prototype.submit;
  HTMLFormElement.prototype.submit = function () {
    recordForm(this, null);
    return submit0.apply(this, arguments);
  };

  // A run fetches the page as the server sent it, before any script ran, so that is what provenance is
  // checked against: the browser's cache still holds it (only-if-cached never goes to the network). The
  // live DOM stands in when the cache has no copy, or when a form post landed here (the cache would hold
  // an earlier GET of this URL, not the post's answer).
  const recordPage = () => {
    const page = {kind: 'request', id: nextId(), via: 'document', method: 'GET', url: location.href, headers: {},
                  body: null, status: 200, response: document.documentElement.outerHTML, t: Math.round(performance.timeOrigin),
                  page: location.pathname};
    let posted = false;
    try { posted = sessionStorage.getItem('__umbraPosted') !== null; sessionStorage.removeItem('__umbraPosted'); } catch {}
    if (!fetch0 || posted) post(page);
    else {
      post({kind: 'sent', id: page.id});
      fetch0.call(window, location.href, {cache: 'only-if-cached', mode: 'same-origin', credentials: 'include'})
        .then(r => r.ok ? r.text() : null)
        .then(raw => post(typeof raw === 'string' && raw !== '' ? {...page, response: raw.slice(0, 1048576)} : page), () => post(page));
    }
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
  Object.defineProperty(window, '__umbraCompiling', {value: recordPage});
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