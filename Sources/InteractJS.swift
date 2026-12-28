// The library the interaction commands call in umbraWorld: the snapshot, refs, target resolution,
// actionability checks and event observers. Installed at document start in every main frame;
// refs live as long as the document does.
let interactJS = #"""
(() => {
if (globalThis.__umbra) return;
const refOf = new WeakMap(), refs = new Map();
let counter = 0, styles = new Map(), labelMaps = new Map(), anchors = new WeakMap(), obs = null;
const doc = Math.random().toString(36).slice(2);  // tells a new document from this one after a navigation
// Computed styles and label lookups are cached for the length of one call.
const fresh = () => { styles = new Map(); labelMaps = new Map(); anchors = new WeakMap(); };
// The page world forwards its navigate events (they never reach an isolated world) under this name.
document.addEventListener('NAV_EVENT', e => { if (obs) obs.nav = JSON.parse(e.detail); });

const ref = el => {
  let r = refOf.get(el);
  if (!r || refs.get(r)?.deref() !== el) { r = 'e' + ++counter; refOf.set(el, r); refs.set(r, new WeakRef(el)); }
  return r;
};
const deref = r => { const el = refs.get(r)?.deref(); return el && el.isConnected ? el : null; };
// What a ref pointed at, to find the same element again when the page re-renders and drops the node.
const prints = new Map();

const CELL = new Set(['li', 'tr', 'article', 'fieldset', 'dialog', 'form', 'section', 'nav']);
function anchorOf(el) {
  for (let n = up(el); n && n.nodeType === 1; n = up(n)) {
    const label = n.getAttribute('aria-label') || (n.getAttribute('aria-labelledby') ? nameOf(n, roleOf(n)) : '');
    if (label) return norm(label);
    if (CELL.has(n.localName) || /^(row|listitem|group)$/.test(n.getAttribute('role'))) {
      if (!anchors.has(n)) anchors.set(n, clip(norm(n.textContent), 80));
      return anchors.get(n);
    }
  }
  return '';
}
const sample = el => clip(norm(el.textContent), 60);
function printOf(el, role, name) {
  const text = name ? '' : sample(el);
  return name || text ? JSON.stringify([el.localName, role, name, text, anchorOf(el)]) : null;
}
// A redraw creates a new node. A control already there, even if hidden, is never a replacement.
// Index just the relevant tags, once per document or shadow root, without retaining any nodes.
function remember(seen, interactive) {
  const roots = new Map(), page = location.href.split('#')[0];
  for (const [key, el] of seen) if (el) {
    const root = el.getRootNode();
    if (!roots.has(root)) roots.set(root, { root: new WeakRef(root), tags: new Set() });
    const group = roots.get(root);
    group.tags.add(CSS.escape(el.localName));
    prints.set(refOf.get(el), { key, interactive, group, page });
  }
  for (const [root, group] of roots) group.before = new WeakSet(root.querySelectorAll([...group.tags].join(',')));
}
// Recover from the same view the agent saw, so a skipped control cannot become the new target.
function heal(r) {
  const p = prints.get(r);
  if (!p || redactions || p.page !== location.href.split('#')[0]) return null;
  const el = outline({ interactive: p.interactive, max: 100000 }, p.key);
  if (!el || el.getRootNode() !== p.group.root.deref() || p.group.before.has(el)) return null;
  // A rendered competitor can be absent from the outline, including in a shadow tree.
  // For an unnamed target even a newly labelled field can still have the original text.
  const [tag, role, name, text, anchor] = JSON.parse(p.key);
  for (const root of scopes(document)) for (const other of root.querySelectorAll(CSS.escape(tag))) {
    if (other !== el && roleOf(other) === role && (name ? nameOf(other, role) === name : sample(other) === text)
        && visible(other) && anchorOf(other) === anchor) return null;
  }
  prints.delete(r);  // A later snapshot will track the replacement under its own ref.
  refs.set(r, new WeakRef(el));
  return el;
}
let redactions = null;
const clean = s => {
  if (!redactions) return s;
  for (const value of redactions) s = s.split(value).join('[redacted]');
  return s.replace(/(?:[a-z][a-z0-9+.-]*:\/\/|www\.)[^\s<>"']+|(?:\/[^\s<>"'?]*)?\?[^\s<>"']+/gi, '[URL redacted]')
    .replace(/\bBearer\s+[^\s"<>]+/gi, 'Bearer [redacted]')
    .replace(/\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b/g, '[redacted]')
    .replace(/\b((?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|password|secret)\s*[:=]\s*)[^\s<>"']+/gi, '$1[redacted]');
};
const norm = s => s ? clean(String(s)).replace(/[\s\u200b]+/g, ' ').trim() : '';
const clip = (s, n) => s.length > n ? s.slice(0, n - 1).trimEnd() + '…' : s;
const quote = s => '"' + s.replace(/"/g, '\\"') + '"';
const win = n => (n.ownerDocument || n).defaultView || window;
const style = el => { let s = styles.get(el); if (!s) styles.set(el, s = win(el).getComputedStyle(el)); return s; };
const isFrame = el => el.localName === 'iframe' || el.localName === 'frame';
const docOf = el => { try { return el.contentDocument; } catch { return null; } };
const SKIP = new Set(['script', 'style', 'noscript', 'template', 'head', 'meta', 'link', 'title', 'base', 'datalist', 'param', 'source', 'track']);

// The flat tree: shadow roots instead of light children, slots replaced by what they show.
const kids = n => {
  if (n.shadowRoot) return n.shadowRoot.childNodes;
  if (n.localName === 'details' && !n.open) return [...n.children].filter(c => c.localName === 'summary').slice(0, 1);
  if (n.localName === 'slot') { const a = n.assignedNodes({ flatten: true }); return a.length ? a : n.childNodes; }
  return n.childNodes;
};
function up(n) {
  if (n.nodeType === 9) return n.defaultView?.frameElement || null;
  // A form can have a field named parentNode or assignedSlot. Follow the actual tree.
  const parent = Reflect.get(Node.prototype, 'parentNode', n);
  const slot = n.nodeType === 1 ? Reflect.get(Element.prototype, 'assignedSlot', n) : null;
  return slot || (parent?.nodeType === 11 ? parent.host : parent);
}

// MARK: Roles, names, states

const INPUT_ROLE = { button: 'button', submit: 'button', reset: 'button', image: 'button', file: 'button', color: 'button',
  checkbox: 'checkbox', radio: 'radio', range: 'slider', number: 'spinbutton', search: 'searchbox' };
const LEAF = new Set(['link', 'button', 'textbox', 'searchbox', 'checkbox', 'radio', 'switch', 'combobox', 'slider',
  'spinbutton', 'option', 'menuitem', 'menuitemcheckbox', 'menuitemradio', 'tab']);
const ACTIVE = new Set([...LEAF, 'listbox', 'treeitem', 'clickable', 'draggable']);
const CONTENT = new Set(['button', 'link', 'heading', 'tab', 'menuitem', 'menuitemcheckbox', 'menuitemradio', 'option',
  'checkbox', 'radio', 'switch', 'treeitem', 'cell', 'columnheader', 'rowheader', 'tooltip']);
const CONTAINER = new Set(['navigation', 'main', 'banner', 'contentinfo', 'complementary', 'form', 'search', 'region',
  'dialog', 'alertdialog', 'list', 'table', 'grid', 'tablist', 'tabpanel', 'menu', 'menubar', 'toolbar', 'radiogroup',
  'tree', 'group', 'listbox']);
const TEXTROLE = new Set(['paragraph', 'listitem', 'cell', 'columnheader', 'rowheader', 'blockquote', 'code', 'caption',
  'label', 'legend', 'term', 'definition', 'alert', 'status', 'note', 'log', 'tooltip']);
const SCOPED = 'article, aside, main, nav, section';

function roleOf(el) {
  const explicit = el.getAttribute('role');
  if (explicit) {
    const r = explicit.trim().split(/\s+/)[0].toLowerCase();
    if (r) return r === 'none' || r === 'presentation' ? '' : r;
  }
  switch (el.localName) {
    case 'a': case 'area': return el.hasAttribute('href') ? 'link' : '';
    case 'button': case 'summary': return 'button';
    case 'input': return el.type === 'hidden' ? '' : INPUT_ROLE[el.type] || (el.list ? 'combobox' : 'textbox');
    case 'select': return el.multiple || el.size > 1 ? 'listbox' : 'combobox';
    case 'textarea': return 'textbox';
    case 'h1': case 'h2': case 'h3': case 'h4': case 'h5': case 'h6': return 'heading';
    case 'img': return el.getAttribute('alt') === '' ? '' : 'img';
    case 'svg': return el.getAttribute('aria-label') || el.querySelector(':scope > title') ? 'img' : '';
    case 'nav': return 'navigation';
    case 'main': return 'main';
    case 'aside': return 'complementary';
    case 'header': return el.closest(SCOPED) ? '' : 'banner';
    case 'footer': return el.closest(SCOPED) ? '' : 'contentinfo';
    case 'form': return 'form';
    case 'search': return 'search';
    case 'section': return el.hasAttribute('aria-label') || el.hasAttribute('aria-labelledby') ? 'region' : '';
    case 'dialog': return 'dialog';
    case 'ul': case 'ol': case 'menu': return 'list';
    case 'li': return 'listitem';
    case 'table': return 'table';
    case 'tr': return 'row';
    case 'td': return 'cell';
    case 'th': return el.getAttribute('scope') === 'row' ? 'rowheader' : 'columnheader';
    case 'p': return 'paragraph';
    case 'blockquote': return 'blockquote';
    case 'pre': return 'code';
    case 'fieldset': case 'details': return 'group';
    case 'option': return 'option';
    case 'progress': return 'progressbar';
    case 'meter': return 'meter';
    case 'iframe': case 'frame': return 'iframe';
    case 'label': return 'label';
    case 'legend': return 'legend';
    case 'caption': case 'figcaption': return 'caption';
    case 'dt': return 'term';
    case 'dd': return 'definition';
  }
  return el.isContentEditable && !(el.parentElement && el.parentElement.isContentEditable) ? 'textbox' : '';
}

// A control's labels, from one pass over the labels of its tree (el.labels walks the document each time).
function labelsOf(el) {
  if (!/^(input|select|textarea|button|meter|output|progress)$/.test(el.localName)) return [];
  const root = el.getRootNode();
  let map = labelMaps.get(root);
  if (!map) {
    labelMaps.set(root, map = new Map());
    for (const l of root.querySelectorAll('label')) { const c = l.control; if (c) map.set(c, [...(map.get(c) || []), l]); }
  }
  return map.get(el) || [];
}

function labelText(n) {
  let s = '';
  for (const c of n.childNodes) {
    if (c.nodeType === 3) s += c.data;
    else if (c.nodeType === 1 && !/^(input|select|textarea|script|style)$/.test(c.localName) && !c.hidden && c.getAttribute('aria-hidden') !== 'true') s += ' ' + labelText(c);
  }
  return s;
}

function contentName(el) {
  let n = norm(el.innerText);
  if (!n) {
    const i = el.querySelector('img[alt]:not([alt=""]), [aria-label], svg title, [title]');
    if (i) n = norm(i.getAttribute('alt') || i.getAttribute('aria-label') || i.getAttribute('title') || i.textContent);
  }
  return n;
}

// Icon-font glyphs live in the Unicode private use area: they are not text anyone can read.
const unglyph = s => norm(s.replace(/[\ue000-\uf8ff]/g, ''));
const hinted = new WeakSet();
// Class and id words that say how a control looks, not what it does.
const LOOK = new Set(['fa', 'fas', 'far', 'fab', 'fal', 'fad', 'fat', 'fw', 'material', 'icons', 'icon', 'glyphicon', 'bi', 'mdi', 'ion', 'ti',
  'btn', 'svg', 'js', 'ng', 'xs', 'sm', 'md', 'lg', 'xl', 'active', 'disabled', 'hover', 'focus', 'selected', 'open', 'ui', 'el', 'is', 'has',
  'item', 'wrapper', 'container', 'outline', 'default', 'primary', 'secondary', 'small', 'large', 'solid', 'regular', 'outlined', 'rounded',
  'sharp', 'twotone', 'symbols', 'round', 'glyph', 'glyphs', 'font', 'the', 'and']);
const HINTED = new Set(['button', 'link', 'clickable', 'draggable', 'menuitem', 'tab', 'switch', 'checkbox', 'radio', 'treeitem', 'menuitemcheckbox', 'menuitemradio']);

// What an icon control with no accessible name is probably for, from the words in its id, classes and
// data-* attributes (or those of the icon inside it): class="fa fa-trash" gives "trash". Only a hint.
function hintOf(el) {
  const found = [];
  const add = text => {
    for (const t of String(text || '').replace(/([a-z])([A-Z])/g, '$1 $2').toLowerCase().split(/[^a-z]+/)) {
      if (t.length > 1 && t.length < 20 && !LOOK.has(t) && !found.includes(t)) found.push(t);
    }
  };
  const scan = n => {
    add(n.id);
    for (const c of n.classList || []) if (!/\d|^(sc|css|jsx|svelte)-/.test(c)) add(c);
    for (const a of n.attributes) {
      if (!a.name.startsWith('data-') || a.name.startsWith('data-umbra')) continue;
      add(a.name.slice(5));
      if (/^[a-z][a-z _-]{1,24}$/i.test(a.value)) add(a.value);
    }
    if (n.localName === 'use') add((n.getAttribute('href') || n.getAttribute('xlink:href') || '').split('#')[1]);
  };
  scan(el);
  for (let queue = [...el.children], i = 0; i < queue.length && i < 8 && found.length < 3; i++) {
    scan(queue[i]);
    if (queue.length < 8) queue.push(...queue[i].children);
  }
  return found.slice(0, 3).join(' ');
}

function nameOf(el, role, hints = true) {
  let n = '';
  hinted.delete(el);
  const by = el.getAttribute('aria-labelledby');
  if (by) {
    const root = el.getRootNode();
    n = norm(by.split(/\s+/).map(id => { const t = root.getElementById ? root.getElementById(id) : null; return t ? t.textContent : ''; }).join(' '));
  }
  n = n || norm(el.getAttribute('aria-label'));
  if (!n) n = norm(labelsOf(el).map(labelText).join(' '));
  if (!n) {
    const t = el.localName;
    if (t === 'img' || t === 'area' || t === 'input' && el.type === 'image') n = norm(el.getAttribute('alt'));
    else if (t === 'input' && /^(submit|reset|button)$/.test(el.type)) n = norm(el.value) || (el.type === 'submit' ? 'Submit' : el.type === 'reset' ? 'Reset' : '');
    else if (t === 'fieldset') n = norm(el.querySelector(':scope > legend')?.textContent);
    else if (t === 'table') n = norm(el.querySelector(':scope > caption')?.textContent);
    else if (t === 'figure') n = norm(el.querySelector(':scope > figcaption')?.textContent);
    else if (t === 'svg') n = norm(el.querySelector(':scope > title')?.textContent);
    else if (t === 'dialog' || role === 'dialog' || role === 'alertdialog') n = norm(el.querySelector('h1, h2, h3, h4, h5, h6')?.textContent);
  }
  if (!n && (role === 'clickable' || role === 'draggable')) n = norm(inlineText(kids(el))[0]) || (norm(el.innerText) ? '' : contentName(el));
  else if (!n && CONTENT.has(role)) n = contentName(el);
  if (!n) n = norm(el.getAttribute('title') || el.getAttribute('placeholder') || el.getAttribute('aria-placeholder'));
  n = unglyph(n);
  if (!n && hints && HINTED.has(role) && !unglyph(el.textContent)) { n = hintOf(el); if (n) hinted.add(el); }
  return clip(n, 100);
}

function checkedOf(el) {
  if (el.localName === 'input') return el.indeterminate ? 'mixed' : el.checked;
  const c = el.getAttribute('aria-checked');
  return c === 'mixed' ? 'mixed' : c === 'true';
}

const disabledOf = el => (el.matches && el.matches(':disabled')) || !!(el.closest && el.closest('[aria-disabled="true"]'));
const area = el => { const r = el.getBoundingClientRect(); return r.width * r.height; };

// With nothing focused, activeElement falls back to the document body.
const fallbackBody = el => el?.localName === 'body' && !el.isContentEditable && !el.hasAttribute('tabindex');

function deepActive() {
  let a = document.activeElement;
  for (;;) {
    if (a && a.shadowRoot && a.shadowRoot.activeElement) a = a.shadowRoot.activeElement;
    else if (a && isFrame(a)) {
      const child = docOf(a), active = child && child.activeElement;
      if (!active || fallbackBody(active)) break;
      a = active;
    } else break;
  }
  return fallbackBody(a) ? null : a;
}

function states(el, role, active) {
  const s = [];
  if (role === 'heading') s.push(`[level=${/^h[1-6]$/.test(el.localName) ? el.localName[1] : el.getAttribute('aria-level') || 2}]`);
  if (/^(checkbox|radio|switch|menuitemcheckbox|menuitemradio)$/.test(role)) {
    const c = checkedOf(el);
    if (c === 'mixed') s.push('[checked=mixed]'); else if (c) s.push('[checked]');
  }
  if (disabledOf(el)) s.push('[disabled]');
  let ex = el.getAttribute('aria-expanded');
  if (ex == null && el.localName === 'summary' && el.parentElement && el.parentElement.localName === 'details') ex = String(el.parentElement.open);
  if (ex === 'true') s.push('[expanded]'); else if (ex === 'false') s.push('[collapsed]');
  if (el.getAttribute('aria-selected') === 'true' || el.localName === 'option' && el.selected) s.push('[selected]');
  const pressed = el.getAttribute('aria-pressed');
  if (pressed === 'true') s.push('[pressed]'); else if (pressed === 'mixed') s.push('[pressed=mixed]');
  if (el.required || el.getAttribute('aria-required') === 'true') s.push('[required]');
  if (el.readOnly && /^(input|textarea)$/.test(el.localName) || el.getAttribute('aria-readonly') === 'true') s.push('[readonly]');
  if (el.getAttribute('aria-invalid') === 'true') s.push('[invalid]');
  if (el.localName === 'input' && !/^(text|checkbox|radio|submit|button|reset|image|search|range|number)$/.test(el.type)) s.push(`[type=${el.type}]`);
  if (el.localName === 'dialog' && el.matches(':modal') || el.getAttribute('aria-modal') === 'true') s.push('[modal]');
  if (active && el === active) s.push('[focused]');
  return s.join(' ');
}

function valueOf(el, role) {
  if (redactions && (/^(input|textarea|select)$/.test(el.localName) || el.isContentEditable || el.hasAttribute('aria-valuenow') || el.hasAttribute('aria-valuetext'))) return '[redacted]';
  const t = el.localName;
  if (t === 'input') {
    if (/^(checkbox|radio|button|submit|reset|image|hidden)$/.test(el.type)) return '';
    if (el.type === 'password') return el.value ? '••••••' : '';
    if (el.type === 'file') return [...el.files].map(f => f.name).join(', ');
    return el.value;
  }
  if (t === 'textarea') return el.value;
  if (t === 'select') return [...el.selectedOptions].map(o => norm(o.label)).join(', ');
  if (el.isContentEditable) return el.innerText;
  if (/^(slider|spinbutton|progressbar|meter|scrollbar)$/.test(role)) return el.getAttribute('aria-valuetext') || el.getAttribute('aria-valuenow') || (el.value != null ? String(el.value) : '');
  return '';
}

function hrefOf(el) {
  if (redactions) return '[URL redacted]';
  const h = el.getAttribute('href');
  if (!h || /^\s*javascript:/i.test(h)) return '';
  try {
    const u = new URL(h, el.baseURI);
    return u.origin === location.origin ? u.pathname + u.search + u.hash : u.href;
  } catch { return h; }
}

// What the snapshot calls an element with no interactive role but a pointer cursor, an onclick
// or draggable=true; only the outermost element of a pointer region counts.
function clickableRole(el) {
  if (/^(html|body)$/.test(el.localName)) return '';
  if (el.getAttribute('draggable') === 'true') return 'draggable';
  const p = up(el);
  return el.hasAttribute('onclick') || style(el).cursor === 'pointer' && !(p && p.nodeType === 1 && style(p).cursor === 'pointer') || listens(el) ? 'clickable' : '';
}

// Whether the page added a click-like listener to this very element (addEventListener, or an onclick
// property): the page-world script answers by cancelling a query event it sees on a marked element.
// Only elements with no role of their own qualify, and not one that fills the page (a delegating wrapper).
const WEAK = new Set(['', 'listitem', 'cell']);
function listens(el) {
  return WEAK.has(roleOf(el)) && !/^(html|body)$/.test(el.localName) && !el.dispatchEvent(new Event('LISTEN_EVENT', { cancelable: true, composed: true }))
    && area(el) < win(el).innerWidth * win(el).innerHeight / 2;
}

function describe(el) {
  if (!el || el.nodeType !== 1) return 'nothing';
  const role = roleOf(el) || clickableRole(el);
  const name = nameOf(el, role) || (ACTIVE.has(role) ? '' : clip(norm(el.innerText || el.textContent), 50));
  if (role) return role + (name ? ' ' + quote(name) + (hinted.has(el) ? ' (hint)' : '') : el.id ? '#' + el.id : '');
  const tag = el.localName + (el.id ? '#' + el.id : '') + (el.classList && el.classList.length ? '.' + [...el.classList].slice(0, 2).join('.') : '');
  return tag + (name ? ' ' + quote(name) : '');
}

// MARK: Visibility and geometry

function visible(el) {
  if (!el || !el.isConnected) return false;
  const s = style(el);
  if (s.display === 'contents') return [...kids(el)].some(n => n.nodeType === 1 && visible(n));
  if (s.visibility !== 'visible' || el.checkVisibility && !el.checkVisibility()) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0;
}

// A control drawn by its label instead (display: none, zero size or a 1-pixel "sr-only" box).
const proxied = el => /^(checkbox|radio|file)$/.test(el.type) && el.localName === 'input' && (!visible(el) || area(el) <= 4)
  && labelsOf(el).some(visible);

// Where an element's frame sits in the top viewport.
function frameOffset(el) {
  let x = 0, y = 0;
  for (let w = win(el); w !== window && w.frameElement; w = win(w.frameElement)) {
    const fe = w.frameElement, r = fe.getBoundingClientRect(), s = style(fe);
    x += r.left + parseFloat(s.borderLeftWidth) + parseFloat(s.paddingLeft);
    y += r.top + parseFloat(s.borderTopWidth) + parseFloat(s.paddingTop);
  }
  return { x, y };
}

// The middle of the element's largest visible box, in the top viewport's CSS pixels.
function point(el) {
  const rects = [...el.getClientRects()];
  if (!rects.length) rects.push(el.getBoundingClientRect());
  let best = null;
  for (const r of rects) {
    let x1 = r.left, y1 = r.top, x2 = r.right, y2 = r.bottom, w = win(el), full = true;
    for (;;) {
      const v = w.visualViewport, vw = v ? v.width : w.innerWidth, vh = v ? v.height : w.innerHeight;
      if (x1 < 0 || y1 < 0 || x2 > vw || y2 > vh) full = false;
      x1 = Math.max(x1, 0); y1 = Math.max(y1, 0); x2 = Math.min(x2, vw); y2 = Math.min(y2, vh);
      const fe = w === window ? null : w.frameElement;
      if (!fe) break;
      const fr = fe.getBoundingClientRect(), fs = style(fe);
      const ox = fr.left + parseFloat(fs.borderLeftWidth) + parseFloat(fs.paddingLeft), oy = fr.top + parseFloat(fs.borderTopWidth) + parseFloat(fs.paddingTop);
      x1 += ox; x2 += ox; y1 += oy; y2 += oy;
      w = win(fe);
    }
    const a = Math.max(0, x2 - x1) * Math.max(0, y2 - y1);
    if (a >= 1 && (!best || a > best.a)) best = { x: (x1 + x2) / 2, y: (y1 + y2) / 2, a, full };
  }
  return best;
}

// The element really under a point: through open shadow roots and same-origin frames.
function deepHit(x, y) {
  let doc = document;
  for (;;) {
    let el = doc.elementFromPoint(x, y);
    while (el && el.shadowRoot) { const inner = el.shadowRoot.elementFromPoint(x, y); if (!inner || inner === el) break; el = inner; }
    const d = el && isFrame(el) ? docOf(el) : null;
    if (!d) return el;
    const r = el.getBoundingClientRect(), s = style(el);
    x -= r.left + parseFloat(s.borderLeftWidth) + parseFloat(s.paddingLeft);
    y -= r.top + parseFloat(s.borderTopWidth) + parseFloat(s.paddingTop);
    doc = d;
  }
}

function hits(target, el, h) {
  for (let n = h; n; n = up(n)) if (n === target || n === el) return true;
  const label = h && h.closest ? h.closest('label') : null;
  return !!label && (label.control === el || label.control === target);
}

// MARK: Snapshot

// The text of inline content, and the part of it no interactive element already names.
function inlineText(nodes) {
  let full = '', own = '';
  for (const n of nodes) {
    if (n.nodeType === 3) { full += n.data; own += n.data; continue; }
    if (n.nodeType !== 1 || SKIP.has(n.localName) || n.getAttribute('aria-hidden') === 'true') continue;
    if (n.localName === 'br') { full += ' '; own += ' '; continue; }
    const s = style(n);
    if (s.display === 'none' || /^(select|textarea|iframe|frame)$/.test(n.localName)) continue;
    if (!inlineLevel(n)) { full += ' '; own += ' '; continue; }
    if (s.visibility !== 'visible') continue;
    if (n.localName === 'img') { const alt = n.getAttribute('alt') || ''; full += alt; own += alt; continue; }
    const [f, o] = inlineText(kids(n)), pad = s.display === 'inline' ? '' : ' ';  // an inline-block is a word of its own
    full += pad + f + pad;
    own += ACTIVE.has(roleOf(n)) || n.hasAttribute('onclick') || n.localName === 'label' && n.control ? ' ' : pad + o + pad;
  }
  return [full, own];
}

const inlineLevel = n => { const d = style(n).display; return d.startsWith('inline') || d === 'contents'; };
const wordy = s => /[\p{L}\p{N}]/u.test(s);

// A block's content in order: runs of inline content (one text line each, when they say
// something no control already says) between its block-level children.
function flow(el, depth, cx, ia, pc, inside, role) {
  let seen;
  const shown = () => seen ??= area(el) > 0 && el.checkVisibility();
  const parts = [];
  let run = null;
  for (const n of kids(el)) {
    if (n.nodeType === 3 || n.nodeType === 1 && (n.localName === 'br' || inlineLevel(n))) (run || parts.push(run = []) && run).push(n);
    else if (n.nodeType === 1) { run = null; parts.push(n); }
  }
  let d = depth, first = true;
  for (const part of parts) {
    if (!Array.isArray(part)) { visit(part, d, cx, ia, false, pc, inside); first = false; continue; }
    const [full, own] = inlineText(part);
    const els = part.filter(n => n.nodeType === 1);
    if (wordy(own) && shown()) {
      const text = clip(norm(full), 160);
      if (first && TEXTROLE.has(role)) { push(cx, depth, `- ${role}: ${text}`); d = depth + 1; }
      else push(cx, d, `- text: ${text}`);
      for (const n of els) visit(n, first && TEXTROLE.has(role) ? d : d + 1, cx, ia, true, pc, inside);
    } else for (const n of els) visit(n, d, cx, ia, true, pc, inside);
    first = false;
  }
}

function push(cx, depth, s) {
  const line = '  '.repeat(depth) + s;
  if (cx.size + line.length + 1 > cx.max) { cx.full = true; return false; }
  cx.lines.push(line);
  cx.size += line.length + 1;
  return true;
}

// An element's box in the top viewport's CSS pixels: x,y,width,height.
function boxOf(el) {
  const r = el.getBoundingClientRect(), o = frameOffset(el);
  return [r.left + o.x, r.top + o.y, r.width, r.height].map(Math.round).join(',');
}

function emit(cx, depth, el, role, proxy) {
  const c = proxy || el;
  const name = proxy ? nameOf(el, 'label') || nameOf(proxy, role) : nameOf(el, role);
  // Labels can point to different controls, and a pointer cursor alone is not an identity.
  if (cx.seen && !proxy && roleOf(el) === role) {
    const key = printOf(el, role, name);
    if (key) cx.seen.set(key, cx.seen.has(key) ? null : el);
  }
  // A lookup follows the same outline budget without giving unseen controls new refs.
  const r = cx.lookup ? '' : cx.seen ? ref(el) : changedRef(el);
  let s = `- ${role}${name ? ' ' + quote(name) + (hinted.has(el) || hinted.has(c) ? ' (hint)' : '') : ''} [ref=${r}]`;
  if (cx.boxes) { const b = boxOf(el); if (b) s += ` box=${b}`; }
  const st = states(c, role, cx.active);
  if (st) s += ' ' + st;
  const v = norm(valueOf(c, role));
  if (v && v !== name) s += ' value=' + quote(clip(v, 100));
  if (role === 'link') { const h = hrefOf(el); if (h) s += ' → ' + clip(h, 120); }
  if (push(cx, depth, s)) cx.refs++;
}

function visit(el, depth, cx, ia, inl, pc, inside) {
  if (cx.full) return;
  if (depth > cx.depth) { cx.depthLimited = true; return; }
  const tag = el.localName;
  if (SKIP.has(tag) || el.getAttribute('aria-hidden') === 'true' || el.inert) return;
  const st = style(el), disp = st.display;
  if (disp === 'none') {
    if (!cx.lookup && tag === 'input' && el.type === 'file' && !proxied(el)) push(cx, depth, `- button${nameOf(el, 'button') ? ' ' + quote(nameOf(el, 'button')) : ''} [ref=${ref(el)}] [type=file] [hidden]`) && cx.refs++;
    return;
  }
  if (inl && !inlineLevel(el)) inl = false;
  const shown = st.visibility === 'visible', cursor = st.cursor;
  const box = () => { const r = el.getBoundingClientRect(); return (r.width > 0 && r.height > 0 || disp === 'contents') && el.checkVisibility(); };
  let role = roleOf(el), proxy = null;
  if (tag === 'label' && el.control) {
    if (!proxied(el.control)) return children(el, depth, cx, ia, inl, cursor, inside);
    proxy = el.control;
    role = roleOf(proxy);
  } else if (proxied(el)) return;
  if (!ACTIVE.has(role) && tag !== 'body' && tag !== 'html') {
    if (inside) { if (WEAK.has(role) && listens(el)) role = 'clickable'; }  // a control with its own listener inside a clickable row
    else if (el.getAttribute('draggable') === 'true') role = 'draggable';
    else if (el.hasAttribute('onclick') || cursor === 'pointer' && pc !== 'pointer' || WEAK.has(role) && listens(el)) role = 'clickable';
  }

  if (ACTIVE.has(role)) {
    const leaf = LEAF.has(role) || tag === 'select';
    if (shown && box()) {
      emit(cx, depth, el, role, proxy);
      if (tag === 'select') {
        const opts = [...el.options], n = Math.min(opts.length, 25);
        for (let i = 0; i < n; i++) push(cx, depth + 1, `- option ${quote(clip(norm(opts[i].label), 80))}${opts[i].selected ? ' [selected]' : ''}${opts[i].disabled ? ' [disabled]' : ''}`);
        if (opts.length > n) push(cx, depth + 1, `- … ${opts.length - n} more options`);
      }
      if (!leaf) children(el, depth + 1, cx, ia, role === 'clickable' || role === 'draggable', cursor, true);
    } else if (!leaf) children(el, depth, cx, ia, inl, cursor, inside);
    return;
  }
  if (role === 'heading') {
    if (shown && box()) {
      push(cx, depth, `- heading ${quote(nameOf(el, role))}${refOf.has(el) ? ` [ref=${ref(el)}]` : ''} ${states(el, role)}`);
      children(el, depth + 1, cx, true, true, cursor, inside);
    }
    return;
  }
  if (role === 'iframe') return frame(el, depth, cx, ia);
  if (ia) return children(el, depth, cx, ia, inl, cursor, inside);
  if (role === 'img') {
    const n = shown && box() ? nameOf(el, role) : '';
    if (n) push(cx, depth, `- img ${quote(n)}`);
    return;
  }
  if (role === 'row') return row(el, depth, cx, cursor, inside);
  if (inl || !shown) return children(el, depth, cx, ia, inl, cursor, inside);
  const name = CONTAINER.has(role) ? nameOf(el, role) : '';
  if (CONTAINER.has(role) && (name || !/^(group|region)$/.test(role))) {
    const at = cx.lines.length;
    if (!push(cx, depth, `- ${role}${name ? ' ' + quote(name) : ''}${states(el, role) ? ' ' + states(el, role) : ''}:`)) return;
    flow(el, depth + 1, cx, ia, cursor, inside, '');
    if (cx.lines.length === at + 1 && !/^(dialog|alertdialog)$/.test(role)) cx.lines.length = at;
    return;
  }
  flow(el, depth, cx, ia, cursor, inside, role);
}

function children(el, depth, cx, ia, inl, pc, inside) {
  for (const n of kids(el)) if (n.nodeType === 1) visit(n, depth, cx, ia, inl, pc, inside);
}

function frame(el, depth, cx, ia) {
  const r = el.getBoundingClientRect();
  if (!r.width || !r.height || style(el).visibility !== 'visible') return;
  const doc = docOf(el), name = nameOf(el, 'iframe');
  let src = redactions ? '' : el.src || '';
  try { const u = new URL(src); if (u.origin === location.origin) src = u.pathname + u.search; } catch {}
  // --look names the first few widgets from other sites, so the next command can read one.
  const id = !ia && !doc && cx.widgets.length < 3 && cx.frames?.[globalThis.__umbraFrame?.widget(el)];
  if (!ia && push(cx, depth, `- iframe${name ? ' ' + quote(name) : ''}${doc ? '' : ' [cross-origin]'}${id ? ` [frame=${id}]` : ''}${src && src !== 'about:blank' ? ' → ' + clip(src, 120) : ''}${doc && doc.body ? ':' : ''}`) && id) cx.widgets.push(id);
  if (doc && doc.body) visit(doc.body, ia ? depth : depth + 1, cx, ia, false, '', false);
}

function row(el, depth, cx, pc, inside) {
  const r = el.getBoundingClientRect();
  if (!r.width || !r.height) return;
  const cells = [...kids(el)].filter(c => c.nodeType === 1 && (/^(td|th)$/.test(c.localName) || /cell|header/.test(c.getAttribute('role') || '')));
  const text = cells.map(c => clip(norm(c.innerText), 80)).join(' | ');
  const shown = /[\p{L}\p{N}]/u.test(text) && push(cx, depth, `- row: ${clip(text, 300)}`);
  children(el, shown ? depth + 1 : depth, cx, true, true, pc, inside);
}

function snapshot(a) {
  if (a._redact) {
    redactions = [location.href];
    for (const root of scopes(document)) for (const el of root.querySelectorAll('[href], [src], [action]')) {
      for (const key of ['href', 'src', 'action']) { const value = el.getAttribute(key); if (value) redactions.push(value); }
    }
    for (const root of scopes(document)) for (const el of root.querySelectorAll('input, textarea, select, [contenteditable], [aria-valuenow], [aria-valuetext]')) {
      for (const value of [el.value, el.isContentEditable ? el.textContent : '', el.getAttribute('aria-valuenow'), el.getAttribute('aria-valuetext')]) {
        if (value != null && String(value)) redactions.push(String(value));
      }
    }
    redactions = [...new Set(redactions)].sort((a, b) => b.length - a.length);
  }
  try { return outline(a); } finally { redactions = null; }
}

function outline(a, lookup) {
  fresh();
  let root = document.body || document.documentElement, note = '';
  if (a.scope) {
    const f = find(a.scope);
    if (!f.el) return { error: f.error };
    root = f.el;
  } else {
    // Behind a modal dialog the page is inert: show the dialog alone.
    const modal = [...document.querySelectorAll('dialog, [aria-modal="true"]')].reverse().find(d => (d.localName !== 'dialog' || d.matches(':modal')) && visible(d));
    if (modal) { root = modal; note = `- note: a modal dialog is open, so only it is shown (--scope body shows the page behind it)\n`; }
  }
  const cx = { lines: [], size: 0, max: Math.max(1, Math.min(100000, a.max ?? 25000)), depth: Math.max(0, Math.min(100, a.depth ?? 100)), depthLimited: false, full: false, refs: 0, active: deepActive(), boxes: !!a.boxes, frames: a._frames, widgets: [] };
  // Only a complete page can establish uniqueness. A partial view can hide a second match.
  cx.lookup = lookup;
  if (!a.scope && !note && !a._redact) cx.seen = new Map();
  if (root) visit(root, 0, cx, !!a.interactive, false, '', false);
  const complete = cx.seen && !cx.full && !cx.depthLimited;
  if (lookup) return complete ? cx.seen.get(lookup) : null;
  prints.clear();
  if (complete) remember(cx.seen, !!a.interactive);
  let text = note + (cx.lines.join('\n') || (a.interactive ? '(nothing interactive is visible)' : '(nothing visible)'));
  if (cx.full) text += `\n… cut at ${cx.max} characters; narrow it with --scope <css>${a.interactive ? '' : ' or --interactive'}, or raise --max`;
  return a._redact ? { text: clean(text), refs: cx.refs, truncated: cx.full || cx.depthLimited, depthLimited: cx.depthLimited, redacted: true }
    : { text, refs: cx.refs, url: location.href, title: document.title, truncated: cx.full || cx.depthLimited, depthLimited: cx.depthLimited, doc, ...(cx.widgets.length && { widgets: cx.widgets }) };
}

// MARK: Targets

// Every document and open shadow root, so CSS reaches into components and same-origin frames.
function scopes(root, out = []) {
  out.push(root);
  for (const el of root.querySelectorAll('*')) {
    if (el.shadowRoot) scopes(el.shadowRoot, out);
    if (isFrame(el) && docOf(el)) scopes(docOf(el), out);
  }
  return out;
}

function byText(raw) {
  let want = norm(raw), exact = false;
  const m = /^(["'])(.*)\1$/.exec(want);
  if (m) { want = norm(m[2]); exact = true; }
  if (!want) return { error: 'text= needs some text', fatal: true };
  const low = want.toLowerCase();
  let best = null, score = 9, length = Infinity, count = 0;
  for (const root of scopes(document)) for (const el of root.querySelectorAll('*')) {
    if (SKIP.has(el.localName)) continue;
    const role = roleOf(el), active = ACTIVE.has(role);
    // Cheap first: the text must be in the subtree, unless an attribute names the element.
    if (!(el.textContent || '').toLowerCase().includes(low) && !(active && (el.attributes.length || labelsOf(el).length))) continue;
    let text;
    if (active) text = nameOf(el, role, false);
    else if ([...el.childNodes].some(n => n.nodeType === 3 && n.data.trim())) text = norm(el.innerText);
    else continue;
    let s;
    if (exact ? text === want : text.toLowerCase() === low) s = active ? 0 : 1;
    else if (!exact && text.toLowerCase().includes(low)) s = active ? 2 : 3;
    else continue;
    if (s > score) continue;
    if (s === score && text.length >= length) { count++; continue; }
    if (!visible(el)) continue;
    if (s < score) count = 0;
    best = el; score = s; length = text.length; count++;
  }
  if (!best) return { error: `no visible element has the text ${quote(want)}` };
  for (let n = best; n; n = up(n)) if (n.nodeType === 1 && (ACTIVE.has(roleOf(n)) || clickableRole(n))) return { el: n, count };
  return { el: best, count };
}

function find(target) {
  const t = String(target || '').trim();
  if (!t) return { fatal: true, error: 'no target given: pass a ref like e5, text=Some text, or a CSS selector' };
  const m = /^@?(e\d+)$/.exec(t);
  if (m) {
    const el = deref(m[1]);
    if (el) return { el, count: 1 };
    if (refs.has(m[1])) { const h = heal(m[1]); if (h) return { el: h, count: 1, healed: m[1] }; }
    return { fatal: true, error: refs.has(m[1]) ? `${m[1]} is no longer on the page; take a new snapshot` : `no element has ref ${m[1]} on this page; take a snapshot first (refs reset when the page changes)` };
  }
  if (/^text=/i.test(t)) return byText(t.slice(5));
  let list;
  try { list = [...document.querySelectorAll(t)]; }
  catch { return { fatal: true, error: `not a valid CSS selector: ${t} (a target is a ref like e5, text=Some text, or a CSS selector)` }; }
  if (!list.some(visible)) list = scopes(document).flatMap(r => [...r.querySelectorAll(t)]);
  if (!list.length) return { error: `nothing matches ${t}` };
  return { el: list.find(visible) || list[0], count: list.length };
}

// MARK: What an action changed

// Which elements are on screen, before an action and after it, and what the DOM did in between. The
// diff finds what CSS alone reveals (a :hover menu), where mutation records would see nothing.
let track = null;
const onScreen = el => el.checkVisibility({ checkVisibilityCSS: true, checkOpacity: true }) && el.getClientRects().length > 0;
// The outermost visible parts the page marks as loading. Only an author's label names one: a draft could be anywhere else.
function stillBusy() {
  const names = [], off = '[aria-busy="true"], [aria-hidden="true"], [inert]';
  for (const el of scopes(document).flatMap(r => [...r.querySelectorAll('[aria-busy="true"]')]).slice(0, 100)) {
    if (!visible(el) || style(el).display !== 'contents' && !onScreen(el) || el.matches('[aria-hidden="true"], [inert]')) continue;
    let n = up(el);
    while (n && !(n.nodeType === 1 && n.matches(off))) n = up(n);
    if (n) continue;
    const by = el.getAttribute('aria-labelledby'), heading = by && el.getRootNode().getElementById(by.trim());
    const label = el.getAttribute('aria-label') || (heading && heading.matches('h1, h2, h3, h4, h5, h6, legend, caption') && !heading.isContentEditable
      && !heading.querySelector('[contenteditable]') ? heading.textContent : '');
    const name = clip(label.replace(/\s+/g, ' ').trim(), 80), id = clip(el.id || '', 40), role = roleOf(el) || el.localName;
    const text = name ? `${role} ${quote(name)}` : role + (id ? '#' + id : '');
    if (!names.includes(text)) names.push(text);
    if (names.length === 3) break;
  }
  return names;
}

function everything(root, out) {
  for (const el of root.querySelectorAll('*')) {
    if (out.length >= 4000) return out;
    if (SKIP.has(el.localName)) continue;
    out.push(el);
    if (el.shadowRoot) everything(el.shadowRoot, out);
  }
  return out;
}

function end() {
  if (!track) return null;
  const t = track;
  track = null;
  clearTimeout(t.timer);
  t.recs.push(...t.mo.takeRecords());
  t.mo.disconnect();
  window.dispatchEvent(new Event('TIMER_END'));
  return t;
}

function begin() {
  end();
  fresh();
  window.dispatchEvent(new Event('TIMER_BEGIN'));
  const t = track = { at: performance.now(), last: 0, before: new Set(), recs: [], mo: null };
  for (const el of everything(document, [])) if (onScreen(el)) t.before.add(el);
  t.mo = new MutationObserver(rs => { t.last = performance.now(); for (const r of rs) if (t.recs.length < 2000) t.recs.push(r); });
  t.mo.observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
  t.timer = setTimeout(end, 15000);
  return {};
}

const STATE_ATTR = /^(aria-(expanded|checked|pressed|selected|disabled|current|hidden)|disabled|open)$/;
const roots = (set, parent) => [...set].filter(el => { const p = parent(el); return !(p && set.has(p)); });

// A line for something that left: removed or hidden, so only what it said.
function leftLine(el) {
  const text = clip(norm(el.getAttribute('aria-label') || el.getAttribute('title') || el.textContent), 50);
  const role = roleOf(el);
  return text || role ? `- ${role || el.localName}${text ? ' ' + quote(text) : ''}` : '';
}

// A change summary can reuse a ref after the control has changed its meaning.
function changedRef(el) {
  const r = ref(el);
  prints.delete(r);
  return r;
}

// The summary of what changed since begin(): new elements as an outline with refs, gone ones, text and state
// changes. Without a.final, only how long the page has been quiet.
function changed(a) {
  if (!track) return {};
  if (!a.final) return { quiet: performance.now() - Math.max(track.last, track.at), timers: !window.dispatchEvent(new Event('TIMER_QUERY', { cancelable: true })) };
  const t = end();
  fresh();
  const now = new Set(), added = new Set();
  for (const el of everything(document, [])) if (onScreen(el)) { now.add(el); if (!t.before.has(el)) added.add(el); }
  const gone = new Set([...t.before].filter(el => !now.has(el)));
  const out = [], limit = 20;
  const room = () => out.length < limit;
  const cx = { lines: [], size: 0, max: 700, depth: 4, depthLimited: false, full: false, refs: 0, active: null, boxes: false };
  for (const el of roots(added, up).slice(0, 8)) {
    cx.lines.length = 0;
    visit(el, 0, cx, false, false, '', false);
    for (const l of cx.lines) if (room()) out.push('+ ' + l.replace(/^(\s*)- /, '$1'));
  }
  if (cx.full && room()) out.push('+ …');
  for (const el of roots(gone, up).slice(0, 8)) { const l = leftLine(el); if (l && room()) out.push('- ' + l.slice(2)); }
  const moved = new Set(), flips = new Set();
  for (const r of t.recs) {
    if (r.type === 'attributes') { if (STATE_ATTR.test(r.attributeName) && r.target.isConnected) flips.add(r.target); continue; }
    const el = r.type === 'characterData' ? r.target.parentElement : r.target;
    if (!el || !now.has(el) || added.has(el) || (r.type === 'childList' && ![...r.addedNodes, ...r.removedNodes].some(n => n.nodeType === 3))) continue;
    let inside = false;
    for (let n = up(el); n && !inside; n = up(n)) inside = added.has(n);
    if (!inside) moved.add(el);
  }
  for (const el of [...moved].filter(el => ![...moved].some(o => o !== el && el.contains(o))).slice(0, 6)) {
    const text = clip(norm(el.innerText || el.textContent), 80), role = roleOf(el) || clickableRole(el);
    if (text && room()) out.push(`~ ${role || el.localName} ${quote(text)}${ACTIVE.has(role) ? ` [ref=${changedRef(el)}]` : ''}`);
  }
  for (const el of [...flips].slice(0, 6)) {
    const role = roleOf(el) || clickableRole(el);
    if (role && now.has(el) && room()) out.push(`~ ${role}${nameOf(el, role) ? ' ' + quote(nameOf(el, role)) : ''} [ref=${changedRef(el)}] ${states(el, role)}`.trimEnd());
  }
  let text = out.join('\n');
  if (text.length > 1024) text = text.slice(0, text.lastIndexOf('\n', 1000)) + '\n…';
  return { lines: text ? text.split('\n') : [] };
}

// MARK: Actions

function receiptState(el) {
  if (!el) return null;
  if (!el.isConnected) return { attached: false };
  const out = { ref: ref(el), attached: true, focused: deepActive() === el };
  if ('value' in el && el.type !== 'password') out.value = clip(String(el.value), 1000);
  if ('checked' in el) out.checked = el.checked;
  if (el.localName === 'select') out.selected = [...el.selectedOptions].map(o => clip(o.value, 200)).slice(0, 100);
  out.text = clip(norm(el.innerText || el.textContent), 500);
  return out;
}

const TEXTY = /^(text|search|email|password|tel|url|number)$/;
const SETTER = /^(date|time|datetime-local|month|week|color|range)$/;
const fillKind = el => el.localName === 'textarea' || el.isContentEditable || el.localName === 'input' && TEXTY.test(el.type) ? 'text'
  : el.localName === 'input' && SETTER.test(el.type) ? 'setter' : '';

// Keep the hit and its composed ancestors. Hover can wrap an unchanged leaf in a link,
// retarget a label or turn an existing field into a submit button.
function clickGuard(hit, el, requested, action) {
  function state(h) {
    const path = [], nodes = new Set([requested, el]);
    let frame = false;
    for (let n = h; n; n = up(n)) {
      path.push(n);
      if (n.nodeType !== 1) continue;
      nodes.add(n);
      // deepHit translates frame offsets. It cannot invert a scaled or rotated frame.
      if (isFrame(n)) frame = true;
      if (frame) {
        const s = style(n);
        if (s.transform !== 'none') {
          const matrix = new DOMMatrix(s.transform);
          matrix.m41 = matrix.m42 = 0;  // translations are already in the frame's bounding box
          if (!matrix.isIdentity) return null;
        }
        if (s.perspective !== 'none' || (s.scale && s.scale !== 'none') || (s.rotate && s.rotate !== 'none')
            || !['1', 'normal', ''].includes(s.zoom)) return null;
      }
    }
    for (const n of nodes) {
      if (n.localName === 'label') {
        path.push(n.control);
        if (n.control) nodes.add(n.control);
      }
      if (n.localName === 'a' || n.localName === 'area') path.push(n.href?.baseVal ?? n.href, n.getAttribute('target'), n.getAttribute('download'));
      if (n.localName === 'input' || n.localName === 'button') {
        path.push(n.type, n.form, disabledOf(n));
        if (n.type === 'radio' || n.type === 'checkbox') path.push(n.name, n.value);
        if (n.type === 'file') path.push(n.multiple, n.accept);
        if (n.form && /^(submit|image)$/.test(n.type)) {
          path.push(n.name, n.value, n.formAction, n.formMethod, n.formTarget, n.formEnctype, n.formNoValidate);
          for (const key of ['action', 'method', 'target', 'enctype', 'noValidate']) {
            path.push(Reflect.get(HTMLFormElement.prototype, key, n.form));
          }
        }
      }
    }
    if (action === 'fill' || action === 'type') path.push(fillKind(el), el.readOnly, el.getAttribute('aria-readonly') === 'true');
    if (action === 'check' || action === 'uncheck') path.push(roleOf(el), checkedOf(el));
    return path;
  }
  const original = state(hit);
  return h => {
    const current = state(h);
    return original && current && current.length === original.length && current.every((v, i) => v === original[i]);
  };
}

function arm(el, kind, sameClick) {
  if (obs) obs.off();
  const o = { target: el, sameClick, before: receiptState(el), seen: {},
    nav: null, link: '', submit: false, unloading: false, prevented: null, files: null, subs: [], from: location.href };
  const on = (t, type, fn, capture = true) => { t.addEventListener(type, fn, capture); o.subs.push(() => t.removeEventListener(type, fn, capture)); };
  const log = e => {
    if (kind === 'input' && e.composedPath()[0] !== el) return;
    // A formatter can dispatch its own input before WebKit delivers the edit.
    if (!(e.type in o.seen) || (kind === 'input' && e.type === 'input' && e.isTrusted)) o.seen[e.type] = e.isTrusted;
    if (e.type === 'mousemove' && e.isTrusted) o.moved = true;
    // Check cancellation after dispatch. A handler can also stop propagation.
    if (e.type === 'keydown' && e.isTrusted) o.keyDown = e;
  };
  for (const w of new Set([window, el ? win(el) : window])) {
    // Never 'wheel': adding or removing that listener makes WebKit restyle the whole document.
    for (const type of ['pointerdown', 'mousedown', 'mouseup', 'click', 'dblclick', 'auxclick', 'contextmenu', 'mousemove', 'mouseover',
      'keydown', 'keyup', 'beforeinput', 'input', 'change']) on(w, type, log);
    on(w, 'click', e => {
      o.prevented = e.defaultPrevented;
      const t = e.composedPath()[0], a = t && t.closest ? t.closest('a[href], area[href]') : null;
      if (!a || win(a) !== window || /^\s*javascript:/i.test(a.getAttribute('href'))) return;
      if (a.hasAttribute('download')) { o.download = true; return; }
      const u = new URL(a.href, location.href);
      if (!u.hash || u.href.split('#')[0] !== location.href.split('#')[0]) o.link = u.href;
    }, false);
    on(w, 'change', e => { const t = e.composedPath()[0]; if (t && t.type === 'file') o.files = [...t.files].map(f => ({ name: f.name, size: f.size })); });
    if (kind === 'right') on(w, 'contextmenu', e => e.preventDefault());  // a native menu would block the daemon
  }
  // Only the top document's navigations matter: a frame navigating leaves the tab where it is.
  on(window, 'submit', e => { if (!e.defaultPrevented) o.submit = true; }, false);
  on(window, 'beforeunload', () => { o.unloading = true; });
  o.off = () => { o.subs.forEach(f => f()); o.subs = []; if (obs === o) obs = null; };
  setTimeout(o.off, 10000);
  obs = o;
}

function observed() {
  const o = obs;
  const out = { url: location.href, title: document.title };
  if (!o) return out;
  o.off();
  out.receipt = { before: o.before, after: receiptState(o.target), document: doc, url: location.href };
  out.receipt.changed = JSON.stringify(out.receipt.before) !== JSON.stringify(out.receipt.after);
  out.events = o.seen;
  out.files = o.files;
  out.download = !!o.download || !!(o.nav && o.nav.download);
  // A cross-document navigate event, unless the page intercepted it (the URL then changed to it at once:
  // a form posting to its own URL leaves the URL alone); failing that, a followed link, a submitted form
  // or beforeunload.
  const n = o.nav, inPlace = url => location.href !== o.from && location.href === url;
  out.navigating = n ? !n.same && !n.download && !inPlace(n.url) : o.unloading || o.submit || !!o.link && !o.prevented && !inPlace(o.link);
  return out;
}

// Finds the target and checks it can take the action: attached, visible, enabled, editable,
// scrolled into view and not covered. The caller retries until its timeout.
// How long the document has gone without changing, watched from the first missing target on.
let lastChange = 0, changes = null;
function quietFor() {
  if (!changes) { changes = new MutationObserver(() => { lastChange = performance.now(); }); changes.observe(document, { subtree: true, childList: true, attributes: true, characterData: true }); lastChange = performance.now(); }
  return performance.now() - lastChange;
}

function prepare(a) {
  const r = prepareTarget(a);
  if (a.track && r.status === 'ok') begin();
  return r;
}

function prepareTarget(a) {
  fresh();
  const f = find(a.target), act = a.action;
  if (!f.el) return { status: f.fatal ? 'error' : 'missing', message: f.error, quiet: quietFor() };
  let el = f.el;
  if (/^(fill|type|check|select|upload)$/.test(act) && el.localName === 'label' && el.control) el = el.control;
  if ((act === 'fill' || act === 'type') && !fillKind(el)) {
    const inner = [...el.querySelectorAll('input, textarea, [contenteditable]')].filter(fillKind);
    if (inner.length === 1) el = inner[0];
  }
  if (act === 'select' && el.localName !== 'select') {
    const inner = el.querySelectorAll('select');
    if (inner.length === 1) el = inner[0];
  }
  const info = { ref: ref(el), desc: describe(el), count: f.count, url: location.href, doc };
  if (f.healed) Object.assign(info, { healed: true, healedFrom: f.healed });
  const fail = (status, why) => Object.assign(info, { status, message: `${info.desc} (${info.ref}) ${why}` });
  const role = roleOf(el);
  if (act === 'fill' || act === 'type') {
    if (!fillKind(el)) return fail('error', `can't be filled; target a text field, textarea or contenteditable${el.localName === 'select' ? ' (use select for a <select>)' : ''}`);
    info.kind = fillKind(el);
    if (el.type === 'password') info.password = true;
  }
  if (act === 'select' && el.localName !== 'select') return fail('error', /combobox|listbox/.test(role)
    ? 'is a custom combobox, not a <select>: click it to open the list, then click the option (take a snapshot to see the options)'
    : 'is not a <select>');
  if ((act === 'check' || act === 'uncheck') && !/^(checkbox|radio|switch|menuitemcheckbox|menuitemradio)$/.test(role)) return fail('error', 'is not a checkbox, radio button or switch');
  if (act === 'check' || act === 'uncheck') info.checked = checkedOf(el) === true;
  if (act === 'upload' && !(el.localName === 'input' && el.type === 'file')) {
    const inner = el.querySelectorAll('input[type=file]');
    if (inner.length === 1) { info.input = ref(inner[0]); info.multiple = !!inner[0].multiple; }
  } else if (act === 'upload') { info.input = info.ref; info.multiple = !!el.multiple; }
  if (act === 'focus') {
    el.focus();
    info.focused = deepActive() === el;
    if (a.arm) arm(el, a.arm);
    return Object.assign(info, { status: 'ok' });
  }
  let target = el;
  if (proxied(el)) target = labelsOf(el).find(visible);
  if (!visible(target)) {
    if (act === 'upload' && info.input) return Object.assign(info, { status: 'ok', hidden: true });
    return fail('hidden', 'is not visible');
  }
  if (/^(click|fill|type|check|uncheck|select|drag)$/.test(act) && disabledOf(el)) return fail('disabled', 'is disabled');
  if ((act === 'fill' || act === 'type') && (el.readOnly || el.getAttribute('aria-readonly') === 'true')) return fail('readonly', 'is read-only');
  if (act === 'select') return Object.assign(info, { status: 'ok' });
  let p = point(target);
  if (!p || !p.full) {
    target.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
    p = point(target);
  }
  if (!p) return fail('hidden', 'is outside the viewport');
  Object.assign(info, { x: p.x, y: p.y, focused: deepActive() === el, draggable: !!(target.closest && target.closest('a[href], img, [draggable=true]')) && target.draggable !== false });
  let h;
  if (a.hitTest !== false) {
    h = deepHit(p.x, p.y);
    // A sticky header or a banner may cover it where it is: try it centred, then at either edge.
    for (const block of ['center', 'start', 'end', 'center']) {
      if (hits(target, el, h)) break;
      target.scrollIntoView({ block, inline: 'center', behavior: 'instant' });
      p = point(target);
      if (!p) return fail('hidden', 'is outside the viewport');
      h = deepHit(p.x, p.y);
    }
    info.x = p.x;
    info.y = p.y;
    if (!hits(target, el, h)) {
      if (style(target).pointerEvents === 'none') return fail('covered', 'does not take pointer events (pointer-events: none)');
      return Object.assign(fail('covered', `is covered by ${describe(h)}${h ? ` (${ref(h)})` : ''}`), { cover: h ? ref(h) : null });
    }
    const sel = h.closest && h.closest('select');
    if (/^(click|check|uncheck|drag)$/.test(act) && sel && !sel.multiple && sel.size <= 1) return fail('error', `is a <select>: choose an option with \`select ${ref(sel)} <option>\` (a click would open a native menu)`);
    if (/^(click|drag)$/.test(act) && h.localName === 'input' && SETTER.test(h.type) && h.type !== 'range') return fail('error', `is a ${h.type} input: set it with \`fill ${ref(h)} <value>\` (a click would open a native picker)`);
  }
  if (a.arm) arm(el, a.arm, h && act !== 'hover' && clickGuard(h, el, f.el, act));
  return Object.assign(info, { status: 'ok' });
}

// A redraw can replace the controls. Only use refs to diagnose a form that mark lost.
function changedField({choices}, form = choices.map(x => deref(x.ref)?.form).find(Boolean)) {
  const fields = form ? [...Reflect.get(HTMLFormElement.prototype, 'elements', form)] : [];
  for (const x of choices) {
    const el = fields.find(e => (e.name || e.id) === x.field &&
      (e.localName === 'input' ? e.type : e.localName) === x.type && (x.value == null || e.value === x.value));
    if (el && x.type === 'select') {
      const options = [...el.selectedOptions];
      const values = options.map(o => o.value).sort();
      if (!disabledOf(el) && !options.some(disabledOf) && JSON.stringify(values) === JSON.stringify(x.values.sort())) continue;
    } else if (el && el.checked === x.checked && (x.value == null || !disabledOf(el))) continue;
    const choice = x.selected?.length ? ' to ' + x.selected.map(quote).join(', ') : '';
    return { changedField: `The page changed ${x.field} after it was set${choice}, so Umbra did not submit the form. Check the page before retrying.` };
  }
}

// A fresh hit test, never a new lookup: a replacement must not inherit a pending click.
// The native queue's completion can time out, so require a trusted move as well.
function clickReady(a) {
  const el = obs?.target, input = a.input && deref(a.input);
  function valid() {
    fresh();
    if (a.doc !== doc || !el || el !== deref(a.ref) || !obs.moved || disabledOf(el)) return false;
    if (a.input && (input?.type !== 'file' || !el.contains(input))) return false;
    const h = deepHit(a.x, a.y);
    return hits(el, el, h) && obs.sameClick(h) && !picker(h.closest('select') || h);
  }
  let ok = valid();
  if (ok && input?.files.length) {
    // Reset so choosing the same file fires change. If :invalid moves the target, undo the reset.
    const saved = new DataTransfer();
    for (const file of input.files) saved.items.add(file);
    input.value = '';
    ok = valid();
    if (!ok) input.files = saved.files;
  }
  const change = ok && a.choices?.length && changedField(a, el.form);
  if (!ok || change) { obs?.off(); end(); }
  return change || { ok };
}

function current(el) { return el.isContentEditable ? el.innerText.replace(/\n$/, '') : el.value; }

// Never focus a field back over the page's own decision to move focus.
function fieldError(el, a) {
  if (!el || !el.isConnected || (a.doc && a.doc !== doc)) return 'the field left the page';
  if (disabledOf(el)) return 'the field became disabled';
  if (el.readOnly || el.getAttribute('aria-readonly') === 'true') return 'the field became read-only';
  if (fillKind(el) !== (a.setter ? 'setter' : 'text')) return 'the field changed type';
  if (!a.setter && deepActive() !== el) return 'the field lost focus. Take a new snapshot before typing.';
}

// WebKit represents a selection inside an email input as a collapsed range in
// its parent. Never credit the selection of an unrelated paragraph as space.
function selectedEmail(el) {
  if (el.type !== 'email' || !el.value || deepActive() !== el) return false;
  const s = win(el).getSelection();
  return !!s && s.isCollapsed && s.anchorNode === el.parentNode && s.toString() === el.value;
}

// A shadow editor's document selection can point outside the shadow root.
function editorRange(el) {
  const s = win(el).getSelection(), root = el.getRootNode();
  if (!s?.rangeCount) return null;
  let r = s.getRangeAt(0);
  if (root.host && s.getComposedRanges) {
    const span = s.getComposedRanges({ shadowRoots: [root] })[0];
    if (!span || !el.contains(span.startContainer) || !el.contains(span.endContainer)) return null;
    r = el.ownerDocument.createRange();
    r.setStart(span.startContainer, span.startOffset);
    r.setEnd(span.endContainer, span.endOffset);
  }
  return el.contains(r.commonAncestorContainer) ? r : null;
}

// An attachment-only draft has no innerText. An empty editor often has a <br>.
function hasAttachment(el) {
  return el.isContentEditable && !!el.querySelector('img,hr,video,audio,canvas,svg,iframe,object,embed,[contenteditable="false"]');
}

function tooLong(el, clear, end, length) {
  if (!(el.maxLength >= 0) || el.type === 'number') return false;
  const selected = end || el.selectionStart == null ? 0 : el.selectionEnd - el.selectionStart;
  const replace = clear || (!end && selectedEmail(el));
  return (replace ? 0 : el.value.length - selected) + length > el.maxLength;
}

// Keep the original selection for the first insert or fallback key. Once typing
// starts a fresh selection could replace text the caller never meant to edit.
function fillStart(a) {
  const el = deref(a.ref), error = fieldError(el, a);
  if (error) return { error };
  const limit = { error: 'the text would exceed the field length limit. No text sent.' };
  if (a.checkOnly) {
    const range = obs?.target === el && obs.selection;
    const moved = { error: 'the page changed the selection. Check the field before retrying.' };
    if (obs?.target !== el || el.type !== obs.fieldType || (a.clear !== undefined && current(el) !== a.initial)) return moved;
    if (el.isContentEditable) {
      const r = editorRange(el);
      if (!range || !r || (a.clear === undefined ? !r.collapsed :
          r.startContainer !== range.anchor || r.startOffset !== range.start ||
          r.endContainer !== range.focus || r.endOffset !== range.end)) return moved;
      // Typing advances the caret but leaves the text after it in place.
      const tail = r.cloneRange();
      tail.collapse(false);
      tail.setEnd(el, el.childNodes.length);
      if (a.clear !== undefined) range.tail = tail.toString().length;
      else if (tail.toString().length !== range.tail) return moved;
    } else if (el.selectionStart != null) {
      if (!range || (a.clear === undefined ? el.selectionStart !== el.selectionEnd || el.value.length - el.selectionEnd !== range.tail :
          el.selectionStart !== range.start || el.selectionEnd !== range.end)) return moved;
    }
    if (el.type === 'email' && a.clear !== undefined && selectedEmail(el) !== obs.emailSelected) return moved;
    if (a.clear !== undefined && tooLong(el, a.clear, false, obs.editLength)) return limit;
    if (a.clear === undefined && (obs.keyDown?.defaultPrevented || !obs.seen.input))
      return { error: 'could not confirm keyboard input. Check the field before retrying.' };
    // Reset before posting the next key. A capture handler can hide its keydown.
    delete obs.seen.input;
    delete obs.seen.beforeinput;
    delete obs.keyDown;
    return {};
  }
  if (tooLong(el, a.clear, a.end, a.length)) return limit;
  if (a.clear) {
    if (el.isContentEditable) win(el).getSelection().selectAllChildren(el); else el.select();
  } else if (a.end) {
    if (el.isContentEditable) { const s = win(el).getSelection(); s.selectAllChildren(el); s.collapseToEnd(); }
    else if (el.selectionStart != null) el.setSelectionRange(el.value.length, el.value.length);
    else if (el.value) return { error: 'cannot place the caret at the end of this field. Use fill with the complete value.' };
  }
  const changed = fieldError(el, a);
  if (changed) return { error: changed };
  arm(el, 'input');
  if (el.isContentEditable) {
    const r = editorRange(el);
    if (!r) return { error: 'the selection left the editor. Check the field before retrying.' };
    obs.selection = { anchor: r.startContainer, start: r.startOffset, focus: r.endContainer, end: r.endOffset };
  } else if (el.selectionStart != null) {
    obs.selection = { start: a.clear ? 0 : a.end ? el.value.length : el.selectionStart,
                      end: a.clear || a.end ? el.value.length : el.selectionEnd };
  }
  const value = current(el);
  obs.fieldType = el.type;
  obs.editLength = a.length;
  obs.clearing = a.clear && !a.length;
  obs.emailSelected = selectedEmail(el);
  if (el.selectionStart != null) obs.selection.tail = value.length - obs.selection.end;
  // A focused editor can have a selection in the middle, even when its events are hidden.
  if (typeof a.insert === 'string' && obs.emailSelected) return { value, expected: a.insert };
  if (typeof a.insert === 'string' && el.selectionStart != null)
    return { value, expected: value.slice(0, el.selectionStart) + a.insert + value.slice(el.selectionEnd) };
  // Formatting can split a selection across nodes. Only use text offsets if they
  // describe the displayed text exactly (block breaks and hidden content may differ).
  if (typeof a.insert === 'string' && el.isContentEditable && value === el.textContent) {
    const r = editorRange(el);
    if (r) {
      const prefix = r.cloneRange();
      prefix.setStart(el, 0);
      prefix.setEnd(r.startContainer, r.startOffset);
      const start = prefix.toString().length;
      return { value, expected: value.slice(0, start) + a.insert + value.slice(start + r.toString().length) };
    }
  }
  return { value, empty: !value && !hasAttachment(el) };
}

function fillCheck(a) {
  const el = deref(a.ref), o = obs;
  if (!el || (a.doc && a.doc !== doc)) return { error: 'the field left the page' };
  const seen = o && o.target === el ? o.seen : {};
  if (o?.clearing && hasAttachment(el))
    return { error: 'the editor still contains an attachment. Check it before retrying.' };
  // Replacing a selection with identical text must at least consume the selection.
  if (a.same && !seen.input && (el.isContentEditable ? !editorRange(el)?.collapsed : selectedEmail(el) || el.selectionStart !== el.selectionEnd))
    return { error: 'could not confirm input. Check the selection before retrying.' };
  return { value: current(el), input: 'input' in seen, beforeinput: 'beforeinput' in seen, trusted: seen.input === true };
}

function setValue(a) {
  const el = deref(a.ref), error = fieldError(el, a);
  if (error) return { error };
  const type = el.type;
  el.focus();
  const changed = fieldError(el, a);
  if (changed) return { error: changed };
  if (el.type !== type || deepActive() !== el)
    return { error: 'the control changed or lost focus. Take a new snapshot before filling it.' };
  el.value = a.value;
  el.dispatchEvent(new InputEvent('input', { bubbles: true, composed: true, inputType: 'insertText', data: a.value }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  if (obs) obs.off();
  return { value: current(el) };
}

// A control whose keyboard activation opens a native popup (a <select> menu, a date or color picker).
const picker = el => !!el && (el.localName === 'select' && !el.multiple && el.size <= 1
  || el.localName === 'input' && SETTER.test(el.type) && el.type !== 'range');

function focused(a) {
  fresh();
  const el = deepActive();
  const change = a?.choices?.length && changedField(a, el?.form);
  if (change) { obs?.off(); end(); return change; }
  if (el && isFrame(el) && !docOf(el)) {
    return { ref: ref(el), desc: describe(el), child: globalThis.__umbraFrame?.focusedChild() || '', url: location.href, doc };
  }
  return el ? { ref: ref(el), desc: describe(el), kind: fillKind(el), picker: picker(el), url: location.href, doc }
    : { url: location.href, doc };
}

function keyPrevented() {
  return { prevented: !!obs?.keyDown?.defaultPrevented, sameTarget: !!obs && obs.target === deepActive() };
}

function armKeys() {
  arm(deepActive(), 'keys');
  return focused();
}

function selectOptions(a) {
  fresh();
  const el = deref(a.ref);
  const changed = { stale: true, error: 'the menu changed. Take a new snapshot before selecting again.' };
  if (a.doc !== doc || el?.localName !== 'select' || disabledOf(el) || !visible(el)) return changed;
  const opts = [...el.options], chosen = new Set(), missing = [];
  for (const v of a.values) {
    const o = opts.find(o => o.value === v) || opts.find(o => norm(o.label) === norm(v)) || opts.find(o => norm(o.label).toLowerCase() === norm(v).toLowerCase());
    if (o) chosen.add(o); else missing.push(v);
  }
  if (missing.length) return { error: `no option ${missing.map(quote).join(', ')} in ${describe(el)}; options: ${opts.slice(0, 30).map(o => quote(norm(o.label))).join(', ')}` };
  if (!el.multiple && chosen.size > 1) return { error: `${describe(el)} takes one option, not ${chosen.size}` };
  const off = [...chosen].find(disabledOf);
  if (off) return { error: `option ${quote(norm(off.label))} in ${describe(el)} is disabled` };
  // Focusing a menu can refresh its choices, even on the same DOM nodes.
  // Expanding a single menu changes its role from combobox to listbox, but not its label.
  const caption = () => nameOf(el, roleOf(el)) || el.id;
  const form = el.form, name = el.name, multi = el.multiple, label = caption();
  // A native popup menu need not give its options layout boxes.
  const hidden = node => node.hidden || node.getAttribute('aria-hidden') === 'true' ||
    style(node).display === 'none' || style(node).visibility === 'hidden';
  const wanted = opts.filter(o => chosen.has(o)).map(o => ({
    option: o, value: o.value, label: o.label, group: o.parentElement, heading: o.parentElement.label,
    concealed: hidden(o) || hidden(o.parentElement)
  }));
  function sameMenu(selected) {
    fresh();
    if (deref(a.ref) !== el || disabledOf(el) || !visible(el) || el.form !== form || el.name !== name ||
        el.multiple !== multi || caption() !== label) return false;
    if (selected && el.selectedOptions.length !== wanted.length) return false;
    // Sorting a multi-select can change DOM order without changing the set.
    return wanted.every(({option: o, value, label, group, heading, concealed}) =>
      o.closest('select') === el && (!selected || o.selected) && !disabledOf(o) &&
      o.value === value && o.label === label && o.parentElement === group && group.label === heading &&
      (hidden(o) || hidden(group)) === concealed);
  }
  el.focus();
  if (!sameMenu(false) || deepActive() !== el) return changed;
  if (!chosen.size) el.selectedIndex = -1;
  else for (const o of el.options) o.selected = chosen.has(o);
  const interrupted = { stale: true, error: 'could not confirm the selection. Check the result in a new snapshot before retrying.' };
  el.dispatchEvent(new Event('input', { bubbles: true, composed: true }));
  if (!sameMenu(true)) return interrupted;
  el.dispatchEvent(new Event('change', { bubbles: true }));
  if (!sameMenu(true)) return interrupted;
  return { selected: [...el.selectedOptions].map(o => norm(o.label)), values: [...el.selectedOptions].map(o => o.value) };
}

function stateOf(a) {
  const el = deref(a.ref);
  return el ? { checked: checkedOf(el) === true } : { error: 'the element left the page' };
}

function scroller(el) {
  for (let n = el; n; n = up(n)) {
    if (n.nodeType !== 1) continue;
    if (n === n.ownerDocument.documentElement || n === n.ownerDocument.body) break;
    const s = style(n);
    if (/(auto|scroll|overlay)/.test(s.overflowY + s.overflowX) && (n.scrollHeight > n.clientHeight || n.scrollWidth > n.clientWidth)) return n;
  }
  return (el ? el.ownerDocument : document).scrollingElement;
}

function scrollState(a) {
  fresh();
  const el = a.ref ? deref(a.ref) : null;
  const s = scroller(el), page = s === s.ownerDocument.scrollingElement;
  if (a.to) {
    const top = a.to === 'top' ? 0 : s.scrollHeight;
    if (page) win(s).scrollTo({ top, left: s.scrollLeft, behavior: 'instant' }); else s.scrollTo({ top, left: s.scrollLeft, behavior: 'instant' });
  } else if (a.reveal && el) el.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' });
  const w = win(s);
  return { x: Math.round(page ? w.scrollX : s.scrollLeft), y: Math.round(page ? w.scrollY : s.scrollTop),
    height: s.scrollHeight, width: s.scrollWidth, view: page ? w.innerHeight : s.clientHeight,
    what: page ? 'page' : describe(s) + ` (${ref(s)})` };
}

function syntheticDrag(a) {
  const src = deref(a.from), dst = deref(a.to);
  if (!src || !dst) return { error: 'an element left the page' };
  const dt = new DataTransfer();
  const fire = (el, type, p) => el.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, composed: true, dataTransfer: dt, clientX: p.x, clientY: p.y }));
  const ps = point(src) || { x: 0, y: 0 }, pd = point(dst) || { x: 0, y: 0 };
  fire(src, 'dragstart', ps);
  fire(src, 'drag', ps);
  fire(dst, 'dragenter', pd);
  const accepted = !fire(dst, 'dragover', pd);
  if (accepted) fire(dst, 'drop', pd); else fire(dst, 'dragleave', pd);
  fire(src, 'dragend', pd);
  return { accepted };
}

function setFiles(a) {
  const el = deref(a.ref);
  if (!el) return { error: 'the file input left the page' };
  if (!el.multiple && a.files.length > 1) return { error: `${describe(el)} takes one file, not ${a.files.length}`, single: true };
  const dt = new DataTransfer();
  for (const f of a.files) dt.items.add(new File([Uint8Array.fromBase64(f.data)], f.name, { type: f.type }));
  el.files = dt.files;
  el.dispatchEvent(new Event('input', { bubbles: true, composed: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  return { files: [...el.files].map(f => ({ name: f.name, size: f.size })) };
}

function filesOf(a) {
  const el = deref(a.ref);
  return { files: el && el.files ? [...el.files].map(f => ({ name: f.name, size: f.size })) : [], seen: obs ? obs.files : null };
}

function get(a) {
  fresh();
  const f = find(a.target);
  if (!f.el) return { status: f.fatal ? 'error' : 'missing', message: f.error };
  const el = f.el, role = roleOf(el), r = el.getBoundingClientRect(), o = frameOffset(el);
  const out = { status: 'ok', ref: ref(el), desc: describe(el), role, name: nameOf(el, role), visible: visible(el), enabled: !disabledOf(el),
    text: norm(el.innerText ?? el.textContent), box: { x: Math.round(r.left + o.x), y: Math.round(r.top + o.y), width: Math.round(r.width), height: Math.round(r.height) } };
  if (fillKind(el) || el.localName === 'select') out.value = el.type === 'password' ? '' : current(el);
  if (/^(checkbox|radio|switch)$/.test(role)) out.checked = checkedOf(el);
  if (a.attr) out.attr = el.getAttribute(a.attr);
  return out;
}


// A fixed-size, document-local baseline cache; no DOM nodes or old documents are retained.
const baselines = new Map();
let baselineID = 0, baselineBytes = 0;
function observe(a) {
  const now = snapshot(a);
  if (now.error) return now;
  if (a._redact) return now;
  const key = JSON.stringify([a.scope || '', !!a.interactive, a.max ?? 25000, a.depth ?? 100]);
  const old = a.since && baselines.get(a.since), compatible = old && old.key === key;
  const token = doc + ':' + ++baselineID;
  const lines = now.text.split('\n');
  const meta = { ...now }; delete meta.text;
  const saved = { key, lines, meta, bytes: JSON.stringify({ token, key, lines, meta }).length * 2 };
  baselines.set(token, saved); baselineBytes += saved.bytes;
  while (baselines.size > 8 || baselineBytes > 524288) {
    const first = baselines.keys().next().value;
    baselineBytes -= baselines.get(first).bytes; baselines.delete(first);
  }
  const out = { ...now, baseline: token, mode: compatible ? 'delta' : 'full' };
  if (a.since && !compatible) out.reset = old ? 'options-changed' : 'baseline-unavailable';
  if (compatible) {
    // Prefix/suffix replacement preserves ordering and duplicate lines, unlike set subtraction.
    let start = 0, end = 0;
    while (start < old.lines.length && start < lines.length && old.lines[start] === lines[start]) start++;
    while (end < old.lines.length - start && end < lines.length - start && old.lines[old.lines.length - 1 - end] === lines[lines.length - 1 - end]) end++;
    const removed = old.lines.slice(start, old.lines.length - end), added = lines.slice(start, lines.length - end);
    out.patch = { start, delete: removed.length, lines: added };
    out.changed = removed.length > 0 || added.length > 0;
    out.text = out.changed ? `@@ line ${start}, remove ${removed.length}, add ${added.length} @@\n` + added.join('\n') : '(no outline changes)';
    for (const key of Object.keys(meta)) if (meta[key] === old.meta[key]) delete out[key];
  }
  out.snapshot = out.text;
  if (a._busy) {
    const busy = stillBusy();
    if (busy.length) out.busy = busy;
  }
  return out;
}

function tableRowWarning(root, rows) {
  const count = root.getAttribute('aria-rowcount')?.trim();
  if (!count) return;
  const n = Number(count);
  if (count !== '-1' && (!/^\d+$/.test(count) || !Number.isSafeInteger(n) || n <= 0)) return;
  const tables = 'table, [role~="table" i], [role~="grid" i], [role~="treegrid" i]';
  if (!root.matches(tables)) return;
  // ARIA counts header rows before any extraction limit, and nested tables own their rows.
  let present = 0;
  for (const row of rows) if (row.closest(tables) === root) present++;
  if (n === -1) return `The table reports an unknown row count. Check for more rows before totaling (${present} present including headers).`;
  if (n !== present) return `The table reports ${n} ${n === 1 ? 'row' : 'rows'} but contains ${present} (including headers). Check the count before totaling.`;
}

function extract(a) {
  fresh();
  const f = find(a.target);
  if (!f.el) return { error: f.error };
  const root = f.el, limit = a.limit ?? 100, textMax = a['text-max'] ?? 1000;
  let kind = a.kind || (root.matches('table') ? 'table' : root.matches('form') ? 'form' : 'list');
  let data, warning, truncated = false, remaining = 100000, nodes = 0;
  const bounded = raw => { const s = String(raw ?? ''); const n = Math.min(textMax, remaining); const value = n ? clip(s, n) : ''; remaining -= value.length; if (s.length > n) truncated = true; return value; };
  const source = el => { nodes++; return { ref: ref(el), text: bounded(norm(el.innerText ?? el.textContent)) }; };
  if (kind === 'table') {
    const rows = root.matches('tr') ? [root] : [...root.querySelectorAll('tr, [role="row"]')];
    warning = tableRowWarning(root, rows);
    truncated = rows.length > limit;
    data = [];
    for (const row of rows.slice(0, limit)) {
      if (nodes >= 1000 || remaining <= 0) { truncated = true; break; }
      const cells = [...row.children].filter(c => c.matches('td, th, [role="cell"], [role="columnheader"], [role="rowheader"]'));
      const count = Math.min(cells.length, 100, 1000 - nodes);
      if (count < cells.length) truncated = true;
      data.push({ ref: ref(row), cells: cells.slice(0, count).map(c => ({ ...source(c), header: c.matches('th, [role="columnheader"], [role="rowheader"]') })) });
    }
  } else if (kind === 'form') {
    const fields = [...root.querySelectorAll('input:not([type="hidden"]), textarea, select')];
    truncated = fields.length > limit;
    data = fields.slice(0, limit).map(el => {
      const field = { ref: ref(el), name: clip(el.name || el.id || '', 200), label: nameOf(el, roleOf(el)), type: el.type || el.localName, required: el.required, disabled: el.disabled };
      if (el.type === 'password') field.redacted = true;
      else if (el.type === 'checkbox' || el.type === 'radio') field.value = el.checked;
      else if (el.localName === 'select' && el.multiple) field.value = [...el.selectedOptions].slice(0, 100).map(o => bounded(o.value));
      else if (el.type === 'number' || el.type === 'range') field.value = el.value !== '' && Number.isFinite(el.valueAsNumber) ? el.valueAsNumber : null;
      else field.value = bounded(el.value);
      return field;
    });
  } else if (kind === 'list') {
    const items = [...root.children].filter(el => el.matches('li, [role="listitem"]'));
    truncated = items.length > limit; data = items.slice(0, limit).map(source);
  } else return { error: 'kind must be table, form or list' };
  if (a.schema !== undefined) {
    const error = schemaRules(a.schema) || schemaCheck(data, a.schema);
    if (error) return { error };
  }
  const out = { data, kind, source: { ref: ref(root), url: location.href, document: doc }, truncated, text: JSON.stringify(data) };
  if (warning) out.warnings = [warning];
  return out;
}

// A deliberately explicit JSON Schema subset; unsupported constraints fail rather than silently pass.
function schemaRules(schema, depth = 0) {
  if (depth > 20) return 'schema nesting exceeds 20';
  if (typeof schema === 'boolean') return null;
  if (!schema || typeof schema !== 'object' || Array.isArray(schema)) return 'schema must be an object or boolean';
  const allowed = new Set(['type', 'properties', 'required', 'additionalProperties', 'items', 'minItems', 'maxItems', 'minLength', 'maxLength', 'minimum', 'maximum', 'enum', 'const', 'description', 'title', '$schema']);
  for (const key of Object.keys(schema)) if (!allowed.has(key)) return `unsupported schema keyword: ${key}`;
  if (schema.type && ![schema.type].flat().every(t => ['null', 'boolean', 'object', 'array', 'number', 'integer', 'string'].includes(t))) return 'unsupported schema type';
  if (schema.required && (!Array.isArray(schema.required) || !schema.required.every(k => typeof k === 'string'))) return 'required must be an array of strings';
  if (schema.enum && !Array.isArray(schema.enum)) return 'enum must be an array';
  for (const key of ['minItems', 'maxItems', 'minLength', 'maxLength', 'minimum', 'maximum']) if (key in schema && (typeof schema[key] !== 'number' || !Number.isFinite(schema[key]))) return `${key} must be a number`;
  if (schema.properties && (typeof schema.properties !== 'object' || Array.isArray(schema.properties))) return 'properties must be an object';
  const nested = Object.values(schema.properties || {});
  for (const key of ['items', 'additionalProperties']) if (key in schema) nested.push(schema[key]);
  for (const child of nested) { const error = schemaRules(child, depth + 1); if (error) return error; }
  return null;
}

function schemaCheck(value, schema, path = '$', depth = 0) {
  if (depth > 20) return 'schema nesting exceeds 20';
  if (schema === true) return null;
  if (schema === false) return `${path}: rejected by schema`;
  if (!schema || typeof schema !== 'object' || Array.isArray(schema)) return `${path}: schema must be an object or boolean`;
  const allowed = new Set(['type', 'properties', 'required', 'additionalProperties', 'items', 'minItems', 'maxItems', 'minLength', 'maxLength', 'minimum', 'maximum', 'enum', 'const', 'description', 'title', '$schema']);
  for (const key of Object.keys(schema)) if (!allowed.has(key)) return `unsupported schema keyword: ${key}`;
  const type = value === null ? 'null' : Array.isArray(value) ? 'array' : typeof value;
  if (schema.type && ![schema.type].flat().some(t => t === type || t === 'integer' && Number.isInteger(value))) return `${path}: expected ${schema.type}, got ${type}`;
  if (schema.enum && !schema.enum.some(v => JSON.stringify(v) === JSON.stringify(value))) return `${path}: outside enum`;
  if ('const' in schema && JSON.stringify(schema.const) !== JSON.stringify(value)) return `${path}: differs from const`;
  if (typeof value === 'number' && (value < (schema.minimum ?? -Infinity) || value > (schema.maximum ?? Infinity))) return `${path}: outside numeric bounds`;
  if (typeof value === 'string' && (value.length < (schema.minLength ?? 0) || value.length > (schema.maxLength ?? Infinity))) return `${path}: outside length bounds`;
  if (Array.isArray(value)) {
    if (value.length < (schema.minItems ?? 0) || value.length > (schema.maxItems ?? Infinity)) return `${path}: outside item bounds`;
    if ('items' in schema) for (let i = 0; i < value.length; i++) { const e = schemaCheck(value[i], schema.items, `${path}[${i}]`, depth + 1); if (e) return e; }
  } else if (value && typeof value === 'object') {
    if (schema.required && (!Array.isArray(schema.required) || schema.required.some(k => !Object.hasOwn(value, k)))) return `${path}: missing required property`;
    for (const key of Object.keys(value)) {
      const rule = schema.properties?.[key] ?? schema.additionalProperties;
      if (rule !== undefined) { const e = schemaCheck(value[key], rule, `${path}.${key}`, depth + 1); if (e) return e; }
    }
  }
  return null;
}

const watches = new Map();
function cancelWatch(id) { watches.get(id)?.(); }
function watch(a) {
  if (watches.size >= 16) return { error: 'at most 16 condition watches per document' };
  const id = a._watch || Symbol();
  return new Promise(resolve => {
    let ended = false, timer, observers = [], listeners = [], watched = new WeakSet();
    const started = performance.now();
    const finish = out => {
      if (ended) return; ended = true; watches.delete(id);
      clearTimeout(timer); observers.forEach(o => o.disconnect()); listeners.forEach(off => off());
      resolve({ ...out, elapsed: Math.round(performance.now() - started), document: doc });
    };
    watches.set(id, () => finish({ matched: false, text: 'condition cancelled' }));
    const check = () => {
      if (ended) return;
      fresh(); const f = find(a.target), el = f.el, state = a.state || 'visible';
      const value = el ? (state === 'value' ? (el.type === 'password' ? null : current(el)) : clip(norm(el.innerText ?? el.textContent), 10000)) : null;
      const matched = state === 'attached' ? !!el : state === 'detached' ? !el : state === 'hidden' ? !el || !visible(el) : state === 'text' || state === 'value' ? !!el && value === a.equals : !!el && visible(el);
      if (matched) return finish({ matched: true, state, ref: el ? ref(el) : null, value, text: `condition ${state} matched` });
      for (const root of scopes(document)) if (!watched.has(root)) {
        watched.add(root); const observer = new MutationObserver(check);
        observer.observe(root, { subtree: true, childList: true, attributes: true, characterData: true }); observers.push(observer);
        for (const name of ['input', 'change', 'transitionend', 'animationend', 'load']) { root.addEventListener(name, check, true); listeners.push(() => root.removeEventListener(name, check, true)); }
      }
    };
    timer = setTimeout(() => finish({ matched: false, text: 'condition timed out' }), a.duration * 1000);
    check();
  });
}

// find(target) → {el, count} or {error, fatal}: the Capture lane resolves --target with it too.
globalThis.__umbra = { find: t => { fresh(); return find(t); }, where: () => ({ title: document.title, url: location.href, doc }), snapshot, observe, extract, watch, cancelWatch, receipt: a => { const f = a.document && a.document !== doc ? {} : a.target ? find(a.target) : { el: deepActive() }; let el = f.el; if (el?.localName === 'label' && el.control) el = el.control; return { state: receiptState(el), url: location.href, document: doc }; }, prepare, begin, changed, observed, fillStart, fillCheck, setValue, focused, armKeys, keyPrevented, selectOptions, stateOf,
  clickReady, changedField, scrollState, syntheticDrag, setFiles, filesOf, get };
})();
"""#
