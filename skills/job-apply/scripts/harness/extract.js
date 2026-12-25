() => {
  const SELECTOR = 'input, select, textarea, [role="combobox"], [role="listbox"], [role="radio"], [role="checkbox"], [role="button"], spl-input, spl-select, spl-checkbox, spl-button, spl-dropzone, spl-textarea, spl-autocomplete, spl-phone-field, button';
  const NOISE_TAGS = new Set(['NAV', 'FOOTER', 'HEADER']);
  const isVisible = (el) => {
    if (!el || !el.getBoundingClientRect) return false;
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) return false;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || cs.opacity === '0') return false;
    return true;
  };
  const inNoise = (el) => {
    let n = el;
    while (n && n.nodeType === 1) {
      if (NOISE_TAGS.has(n.tagName)) return true;
      n = n.parentElement;
    }
    return false;
  };
  const shadowPath = (el) => {
    const path = [];
    let n = el;
    while (n) {
      const root = n.getRootNode && n.getRootNode();
      if (root && root.host) {
        const h = root.host;
        path.unshift(h.tagName.toLowerCase() + (h.id ? '#' + h.id : '') + (h.className && typeof h.className === 'string' && h.className.split(' ')[0] ? '.' + h.className.split(' ')[0] : ''));
        n = h;
      } else {
        break;
      }
    }
    return path;
  };
  const labelFor = (el) => {
    let parts = [];
    try {
      if (el.labels && el.labels.length) {
        for (const l of el.labels) parts.push((l.innerText || l.textContent || '').trim());
      }
    } catch (e) {}
    const aria = el.getAttribute && el.getAttribute('aria-label');
    if (aria) parts.push(aria.trim());
    const lb = el.getAttribute && el.getAttribute('aria-labelledby');
    if (lb) {
      for (const id of lb.split(/\s+/)) {
        const root = el.getRootNode();
        const t = (root.getElementById && root.getElementById(id)) || document.getElementById(id);
        if (t) parts.push((t.innerText || t.textContent || '').trim());
      }
    }
    // custom element label attribute / parent text (spl-input etc.)
    const tag = (el.tagName || '').toLowerCase();
    if (tag.startsWith('spl-')) {
      const la = el.getAttribute('label');
      if (la) parts.push(la.trim());
      const ph = el.getAttribute('placeholder');
      if (ph) parts.push('placeholder:' + ph.trim());
    }
    // closest label/field wrapper text
    try {
      const wrap = el.closest('label');
      if (wrap && !parts.length) parts.push((wrap.innerText || '').trim());
    } catch (e) {}
    const ph = el.getAttribute && el.getAttribute('placeholder');
    if (ph && !parts.length) parts.push('placeholder:' + ph.trim());
    return parts.filter(Boolean).join(' | ').replace(/\s+/g, ' ').slice(0, 220);
  };
  const deepAll = (root, sel, acc) => {
    acc = acc || [];
    try {
      for (const el of root.querySelectorAll(sel)) acc.push(el);
      for (const el of root.querySelectorAll('*')) {
        if (el.shadowRoot) deepAll(el.shadowRoot, sel, acc);
      }
    } catch (e) {}
    return acc;
  };
  const els = deepAll(document, SELECTOR);
  const seen = new Set();
  const controls = [];
  const buttons = [];
  const errors = [];
  for (const el of els) {
    if (seen.has(el)) continue;
    seen.add(el);
    const tag = (el.tagName || '').toLowerCase();
    const isButton = tag === 'button' || tag === 'spl-button' || el.getAttribute('role') === 'button' && tag !== 'input';
    const vis = isVisible(el);
    if (!vis || inNoise(el)) continue;
    const type = (el.getAttribute && el.getAttribute('type')) || '';
    const item = {
      tag,
      type,
      id: el.id || null,
      name: el.getAttribute && el.getAttribute('name') || null,
      role: el.getAttribute && el.getAttribute('role') || null,
      value: (tag === 'select') ? (el.value || '') : ((el.value !== undefined && el.value !== null) ? String(el.value).slice(0, 200) : (el.getAttribute && el.getAttribute('value')) || ''),
      checked: (tag === 'input' || tag === 'spl-checkbox') ? !!el.checked : (el.hasAttribute && el.hasAttribute('checked') ? el.getAttribute('checked') : null),
      required: !!(el.required || el.getAttribute && el.getAttribute('required') !== null || el.getAttribute && el.getAttribute('aria-required') === 'true'),
      disabled: !!el.disabled || (el.getAttribute && el.getAttribute('aria-disabled') === 'true'),
      placeholder: el.getAttribute && el.getAttribute('placeholder') || null,
      label: labelFor(el),
      text: isButton ? ((el.innerText || el.textContent || el.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ').slice(0, 120)) : null,
      shadow_path: shadowPath(el),
      rect: (() => { const r = el.getBoundingClientRect(); return [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]; })(),
    };
    if (tag === 'select') {
      item.options = Array.from(el.options || []).map(o => ({ value: o.value, text: (o.textContent || '').trim().slice(0, 100), selected: o.selected }));
    }
    if (tag === 'spl-select' || tag === 'spl-input' || tag === 'spl-checkbox') {
      const attrs = {};
      for (const a of Array.from(el.attributes || [])) {
        if (['id', 'name', 'label', 'required', 'value', 'placeholder', 'type', 'disabled', 'name', 'class'].includes(a.name) || a.name.startsWith('data-')) attrs[a.name] = String(a.value).slice(0, 120);
      }
      item.attrs = attrs;
    }
    if (isButton) buttons.push(item); else controls.push(item);
  }
  // visible errors / validation messages
  for (const el of deepAll(document, '[role="alert"], [aria-live], .error, .errors, [class*="error"], [class*="Error"], [class*="invalid"], [data-testid*="error"], spl-helper-text')) {
    if (!isVisible(el) || inNoise(el)) continue;
    const txt = (el.innerText || el.textContent || '').trim().replace(/\s+/g, ' ');
    if (txt && txt.length < 300) errors.push({ tag: el.tagName.toLowerCase(), cls: String(el.className || '').slice(0, 80), text: txt });
  }
  const dedupErrors = [];
  const est = new Set();
  for (const e of errors) { const k = e.tag + '|' + e.cls + '|' + e.text; if (!est.has(k)) { est.add(k); dedupErrors.push(e); } }
  return {
    url: location.href,
    title: document.title,
    extracted_at: new Date().toISOString(),
    viewport: [window.innerWidth, window.innerHeight],
    totals: {
      controls: controls.length,
      required_controls: controls.filter(c => c.required).length,
      buttons: buttons.length,
    },
    controls,
    buttons,
    errors: dedupErrors.slice(0, 40),
  };
}
