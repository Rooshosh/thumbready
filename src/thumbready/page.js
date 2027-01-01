// Runs inside the page, once per document. Measures; changes nothing a visitor would see.
(() => {
  if (window.__thumbready) return 'here';
  const CONTROLS = 'a[href],button,input:not([type=hidden]),select,textarea,summary,label,' +
    '[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[role=switch],[onclick]';
  const TYPED = 'input:not([type]),input[type=text],input[type=email],input[type=tel],input[type=url],' +
    'input[type=search],input[type=password],input[type=number],textarea';
  const ids = new WeakMap(), elements = [];
  const idOf = el => { if (!ids.has(el)) { ids.set(el, elements.length); elements.push(el); } return ids.get(el); };

  const parent = el => el.parentElement || (el.getRootNode().host ?? null);
  // Meant for screen readers only: cut down to nothing, whatever size its box has. "Skip to content" is like that in most shops.
  const cutAway = el => {
    for (let e = el; e && e !== document.body; e = parent(e)) {
      const s = getComputedStyle(e), [top, right, bottom, left] = (/^rect\((.*)\)$/.exec(s.clip)?.[1] ?? '').split(/,?\s+/).map(parseFloat);
      if (/absolute|fixed/.test(s.position) && right - left <= 1 && bottom - top <= 1 ||
        /^(inset\(([5-9]\d|100)(\.\d+)?%\)|circle\(0)/.test(s.clipPath)) return true;
    }
    return false;
  };
  const visible = el => (el.checkVisibility
    ? el.checkVisibility({opacityProperty: true, visibilityProperty: true})
    : !!el.getClientRects().length) && !cutAway(el);

  // A link that wraps over two lines has a bounding box whose centre is in neither line.
  const box = el => {
    let best = null;
    for (const r of el.getClientRects()) if (!best || r.width * r.height > best.width * best.height) best = r;
    return best && best.width > 1 && best.height > 1 ? best : null;
  };

  const pinned = el => {
    for (let e = el; e; e = parent(e)) if (/fixed|sticky/.test(getComputedStyle(e).position)) return true;
    return false;
  };
  // Scrolled out of a carousel or a collapsed panel: not something a finger can aim at right now.
  const clipped = (el, x, y) => {
    for (let e = el; e && e !== document.body; e = parent(e)) {
      const s = getComputedStyle(e);
      if (e !== el && /hidden|clip|auto|scroll/.test(s.overflowX + s.overflowY)) {
        const r = e.getBoundingClientRect();
        if (x < r.left || x > r.right || y < r.top || y > r.bottom) return true;
      }
      if (s.position === 'fixed') return false;
    }
    return false;
  };

  const selector = el => {
    let s = el.tagName.toLowerCase();
    if (el.id) return s + '#' + el.id;
    const classes = [...el.classList].slice(0, 2).join('.');
    if (classes) s += '.' + classes;
    const name = el.getAttribute('name');
    return name ? s + `[name="${name}"]` : s;
  };
  const text = el => (el.getAttribute('aria-label') || el.innerText || el.placeholder || el.value || el.title || '')
    .trim().replace(/\s+/g, ' ').slice(0, 60);
  const inSentence = el => el.tagName === 'A' && getComputedStyle(el).display === 'inline' &&
    [...(parent(el)?.childNodes ?? [])].some(n => n.nodeType === 3 && n.textContent.trim());

  const describe = el => {
    const r = box(el);
    return {
      id: idOf(el), selector: selector(el), text: text(el), pinned: pinned(el), inSentence: inSentence(el),
      font: parseFloat(getComputedStyle(el).fontSize),
      ...(r && {x: r.left + r.width / 2, y: r.top + r.height / 2,
                box: [r.left, r.top, r.width, r.height]}),
    };
  };
  const usable = el => {
    if (!visible(el) || !box(el) || el.disabled || el.closest('[inert]')) return false;
    if (getComputedStyle(el).pointerEvents === 'none') return false;
    if (parent(el)?.closest('a[href],button')) return false;  // the outer control is the one people aim at
    // A label only counts when it stands in for a hidden checkbox, radio or file input.
    if (el.tagName === 'LABEL') return !!el.control && /checkbox|radio|file/.test(el.control.type) && !(visible(el.control) && box(el.control));
    return true;
  };

  // While armed, every touch is noted and then swallowed before the page sees it:
  // links do not open, forms do not submit, menus stay shut.
  // How far the visible area sits from the origin of client coordinates. Not offsetTop: with the
  // keyboard open, iOS 27 reports offsetTop 284 while pageTop - scrollY, and the screen, say 0.
  const offset = () => ({scale: visualViewport.scale, left: visualViewport.pageLeft - scrollX, top: visualViewport.pageTop - scrollY});

  let armed = false, touches = [], lifted = 0;
  const swallow = e => {
    if (!armed) return;
    if (e.type === 'touchstart') {
      const t = e.changedTouches[0];
      touches.push({x: t.clientX, y: t.clientY, path: e.composedPath()});
    }
    if (e.type === 'touchend' || e.type === 'touchcancel') lifted++;
    if (e.cancelable) e.preventDefault();
    e.stopImmediatePropagation();
  };
  for (const type of ['pointerdown', 'pointerup', 'touchstart', 'touchmove', 'touchend', 'touchcancel', 'mousedown', 'mouseup', 'click', 'contextmenu'])
    addEventListener(type, swallow, {capture: true, passive: false});

  // A card that is one big link, laid over a link to the same place: the finger gets where it was going.
  const goes = el => el.closest?.('a[href]')?.href;
  const same = (el, path) => { const to = goes(el); return !!to && !/#$/.test(to) && path.some(e => goes(e) === to); };
  const reaches = (el, path) => path.includes(el) || same(el, path) || (path[0].contains?.(el) ?? false) ||
    (el.labels && [...el.labels].some(l => path.includes(l))) || (el.tagName === 'LABEL' && path.includes(el.control));

  // Small to look at, and yet a finger beside it still counts: in many shops the whole card answers, though its link is
  // one line of text. Seen once is enough.
  const roomy = new WeakSet();
  const feels = el => {
    const r = box(el);
    if (r.width >= 24 && r.height >= 24) return false;
    // The places for a fingertip that the control lies in: around its middle, or from one of its ends, as at the top of a card.
    const spans = (from, to) => to - from >= 24 ? [[(from + to) / 2]] : [(from + to) / 2 - 11.5, from + 0.5, to - 23.5].map(a => [a, a + 23]);
    const hits = (a, b) => {
      const path = [];
      for (let e = el.getRootNode().elementFromPoint(a, b); e; e = parent(e)) path.push(e);
      return path.length > 0 && (path[0] === el || !path[0].contains(el)) && reaches(el, path);  // the page around it is no answer
    };
    if (!roomy.has(el) && spans(r.left, r.right).some(xs => spans(r.top, r.bottom).some(ys => xs.every(x => ys.every(y => hits(x, y)))))) roomy.add(el);
    return roomy.has(el);
  };

  const WINDOW = 'dialog,[aria-modal=true],[role=dialog],[role=alertdialog]', BUTTONS = 'a[href],button,input:not([type=hidden]),[role=button],iframe';
  // Name the banner, not the paragraph inside it that happened to catch the finger, and the window, not the dark behind it.
  const layer = path => path.find(e => /fixed|sticky/.test(getComputedStyle(e).position)) ?? path[0] ?? document.body;
  const dark = on => {
    const r = on.getBoundingClientRect();
    return pinned(on) && r.width > document.documentElement.clientWidth * 0.9 && r.height > innerHeight * 0.9 && !on.matches(WINDOW) && !on.querySelector(BUTTONS);
  };
  const cover = path => {
    const on = layer(path), open = dark(on) && [...document.querySelectorAll(WINDOW)].find(d => visible(d) && box(d) && d.querySelector(BUTTONS));
    return open || on;
  };
  // Along the top or the bottom, with the page beside it free to use.
  const aside = by => {
    const r = by.getBoundingClientRect(), low = innerHeight - r.bottom < 30;
    if (r.height > innerHeight / 2 || !low && r.top > 30) return false;
    const path = [];
    for (let e = document.elementFromPoint(innerWidth / 2, low ? r.top / 2 : (r.bottom + innerHeight) / 2); e; e = parent(e)) path.push(e);
    const on = layer(path);
    return !by.contains(on) && !dark(on);
  };
  const over = path => { const by = cover(path); return {...describe(by), aside: aside(by), closes: by.tagName === 'IFRAME' || !!by.querySelector(BUTTONS)}; };

  window.__thumbready = {
    arm(on) { armed = on; touches = []; lifted = 0; return 1; },
    async arrived(count) {  // a touch can reach a busy page seconds after the finger has gone
      for (const end = performance.now() + 5000; lifted < count && performance.now() < end;) await new Promise(done => setTimeout(done, 50));
      return lifted;
    },
    view() {
      const d = document.documentElement;
      return {...offset(), layoutWidth: d.clientWidth, contentWidth: d.scrollWidth, contentHeight: d.scrollHeight,
              scrollX: Math.round(scrollX), scrollY: Math.round(scrollY), innerHeight, screenWidth: screen.width};
    },
    async rest() {  // a busy page is still catching up when the finger has already lifted
      for (let last = NaN, same = 0, i = 0; same < 3 && i < 30; i++) {
        await new Promise(done => setTimeout(done, 50));
        same = scrollY === last ? same + 1 : 0;
        last = scrollY;
      }
      return Math.round(scrollY);
    },
    controls() {
      return [...document.querySelectorAll(CONTROLS)].filter(usable).map(el => ({...describe(el), roomy: feels(el)}))
        .filter(c => !clipped(elements[c.id], c.x, c.y));
    },
    fields() { return [...document.querySelectorAll(TYPED)].filter(el => usable(el) && !el.readOnly && el.inputMode !== 'none').map(describe); },
    find(query) {
      let found;
      if (query.startsWith('text=')) {
        const want = query.slice(5).toLowerCase();
        found = [...document.querySelectorAll(CONTROLS)].filter(el => usable(el) && text(el).toLowerCase().includes(want))
          .sort((a, b) => text(a).length - text(b).length);
      } else found = [...document.querySelectorAll(query)].filter(el => visible(el) && box(el));
      return found.length ? describe(found[0]) : null;
    },
    async where(id) {  // waits until the element has stopped moving
      const el = elements[id];
      let r = el?.isConnected && box(el);
      for (let i = 0; r && i < 20; i++) {
        await new Promise(done => setTimeout(done, 80));
        const n = box(el);
        if (!n || (Math.abs(n.top - r.top) < 0.5 && Math.abs(n.left - r.left) < 0.5)) { r = n; break; }
        r = n;
      }
      return r ? describe(el) : null;
    },
    // Touching an embedded frame would really press what is inside it, so those are never touched.
    frameAt(id) {
      const c = describe(elements[id]), top = c.box && document.elementFromPoint(c.x, c.y);
      return top && top.tagName === 'IFRAME' ? over([top]) : null;
    },
    touched(points) {  // [[id, x, y]] in page coordinates -> what each of those touches hit
      return points.map(([id, x, y]) => {
        const el = elements[id], t = touches.find(t => Math.abs(t.x - x) < 3 && Math.abs(t.y - y) < 3);
        if (!t) return {id, result: 'lost'};
        if (reaches(el, t.path)) return {id, result: 'hit'};
        const r = el.isConnected && box(el);
        if (!r || x < r.left || x > r.right || y < r.top || y > r.bottom) return {id, result: 'moved'};
        return {id, result: 'covered', by: over(t.path.filter(e => e.nodeType === 1))};
      });
    },
    // Fields whose right end is cut off by the panel around them. Safari ignores border-box on date and time fields.
    cut() {
      return [...document.querySelectorAll('input,select,textarea')].filter(usable).map(el => {
        const r = box(el);
        if (r.width < 40 || r.height < 16) return null;  // checkboxes and the like
        for (let e = parent(el); e && e !== document.body && e !== document.documentElement; e = parent(e)) {
          const b = e.getBoundingClientRect(), edge = b.left + e.clientLeft + e.clientWidth;
          if (/hidden|clip/.test(getComputedStyle(e).overflowX) && r.left < edge && r.right > edge + 3)
            return {...describe(el), over: Math.round(r.right - edge)};
        }
        return null;
      }).filter(Boolean);
    },
    async focused(id) {  // measured once the keyboard and Safari's own scrolling have come to rest
      const el = elements[id], v = visualViewport;
      let r = null, last = '';
      for (let i = 0, same = 0; i < 40 && same < 4; i++) {
        await new Promise(done => setTimeout(done, 100));
        r = el.isConnected && box(el);
        const now = r ? [r.top, r.left, v.pageTop - scrollY, v.pageLeft - scrollX, v.scale, v.height].map(Math.round).join() : 'gone';
        same = now === last ? same + 1 : 0;
        last = now;
      }
      if (!r) return null;
      const top = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      const on = document.activeElement === el;
      return {on, ...describe(el), ...offset(),
              by: on && top && top !== el && !el.contains(top) && !top.contains(el) ? describe(top) : null};
    },
    wide() {  // the innermost elements that stick out past the right or left edge
      const w = Math.min(document.documentElement.clientWidth, screen.width);
      const out = [...document.body.querySelectorAll('*')].filter(el => {
        const r = el.getBoundingClientRect();
        const slid = pinned(el) ? 0 : scrollX;
        if (!r.width || !r.height || (r.right + slid <= w + 1 && r.left + slid >= -1) || !visible(el)) return false;
        return !clipped(el, Math.max(w + 1, r.right - 1), r.top + r.height / 2);
      });
      return out.filter(el => !out.some(o => o !== el && el.contains(o))).slice(0, 8).map(describe);
    },
  };
  return 'new';
})()
