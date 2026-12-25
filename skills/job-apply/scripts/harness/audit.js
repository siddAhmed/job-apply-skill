() => {
  const isVisible = (el) => {
    if (!el || !el.getBoundingClientRect) return false;
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) return false;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') return false;
    return true;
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
  const labelFor = (el) => {
    let parts = [];
    try { if (el.labels && el.labels.length) for (const l of el.labels) parts.push((l.innerText || l.textContent || '').trim()); } catch (e) {}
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
    if (!parts.length) {
      try { const lbl = el.closest('[id^=fieldSpecContainer]') ; if (lbl) { const l = lbl.querySelector('label'); if (l) parts.push((l.innerText || '').trim()); } } catch (e) {}
    }
    return parts.filter(Boolean).join(' | ').replace(/\s+/g, ' ').slice(0, 220);
  };
  const isRequired = (el) => !!(el.required || (el.getAttribute && (el.getAttribute('required') !== null || el.getAttribute('aria-required') === 'true' || el.getAttribute('data-required') === 'true')));
  const hasInnerControl = (el) => {
    if (el.shadowRoot) {
      if (el.shadowRoot.querySelector('input, select, textarea')) return true;
    }
    return false;
  };
  const all = deepAll(document, 'input, select, textarea, spl-input, spl-select, spl-checkbox, spl-autocomplete, spl-phone-field, spl-textarea, spl-dropzone');
  const req = [];
  const seen = new Set();
  for (const el of all) {
    const tag = el.tagName.toLowerCase();
    if (['spl-input', 'spl-select', 'spl-checkbox', 'spl-autocomplete', 'spl-phone-field', 'spl-textarea', 'spl-dropzone'].includes(tag) && hasInnerControl(el)) continue;
    if (tag === 'spl-dropzone') continue;
    if (el.getAttribute('role') === 'combobox' && tag !== 'input') continue;
    if (tag === 'input' && ['hidden'].includes((el.getAttribute('type') || '').toLowerCase())) continue;
    let required = isRequired(el);
    const cls = String(el.className || '');
    const isSelect2Hidden = tag === 'select' && cls.includes('select2-hidden-accessible');
    let pseudo = null;
    if (tag === 'input' && (el.getAttribute('type') || '').toLowerCase() === 'file') {
      const tid = el.getAttribute('data-testid') || '';
      if (!(required || el.getAttribute('aria-required') === 'true' || tid === 'input-resume' || ['resume', 'resumeFile'].includes(el.id))) continue;
      required = true;
    }
    if (isSelect2Hidden) {
      const cont = el.closest('[id^="ui-widget"]');
      const spec = el.closest('[id^="fieldSpecContainer"]');
      if (!spec) continue;
      const lab = spec.querySelector('label');
      const reqLabel = spec.classList.contains('isRequired') || (lab && lab.classList.contains('requiredField'));
      if (!reqLabel) continue;
      const sel = cont ? cont.querySelector('.select2-selection__rendered, .select2-selection--multiple') : null;
      const val = sel ? (sel.innerText || '').trim() : '';
      req.push({ tag: 'select2', id: el.id, type: null, value: val, checked: null, visible: cont ? isVisible(cont) : false, label: lab ? (lab.innerText || '').trim() : '' });
      continue;
    }
    if (!required) continue;
    if (!isVisible(el)) continue;
    if (seen.has(el)) continue;
    seen.add(el);
    let value = '';
    if (tag === 'input') value = (el.type === 'checkbox' || el.type === 'radio') ? (el.checked ? 'checked' : '') : (el.value || '');
    if (tag === 'input' && !value && (el.className || '').includes('select__input')) {
      const ctrl = el.closest('.select__control') || (el.parentElement && el.parentElement.parentElement);
      const sv = ctrl ? ctrl.querySelector('.select__single-value') : null;
      if (sv) value = (sv.innerText || sv.textContent || '').trim();
    }
    else if (tag === 'select') { const o = el.options[el.selectedIndex]; value = o ? (o.textContent || '').trim() : ''; if (el.value === '' || value === '' || /^select|^not required$/i.test(value)) value = ''; }
    else value = el.value || (el.innerText || '').trim();
    req.push({ tag, id: el.id || null, type: el.getAttribute('type'), value: String(value).slice(0, 120), checked: tag === 'input' ? !!el.checked : null, visible: true, label: labelFor(el) });
  }
  const invalid = [];
  for (const el of all) {
    const tag = el.tagName.toLowerCase();
    if (tag !== 'input' && tag !== 'select' && tag !== 'textarea') continue;
    if (!isVisible(el)) continue;
    let inv = false;
    try { inv = el.matches(':invalid'); } catch (e) {}
    if (inv) invalid.push({ tag, id: el.id || null, type: el.getAttribute('type'), label: labelFor(el) });
  }
  const files = [];
  for (const el of deepAll(document, 'input[type=file]')) {
    files.push({ id: el.id || null, testid: el.getAttribute('data-testid'), visible: isVisible(el), files: Array.from(el.files || []).map(f => f.name) });
  }
  const errors = [];
  for (const el of deepAll(document, '[role="alert"], [aria-live], .error, .errors, [class*="error"], [class*="Error"], [class*="invalid"], [data-testid*="error"], .field-validation-error, spl-helper-text, [class*="HelperText"]')) {
    if (!isVisible(el)) continue;
    const txt = (el.innerText || el.textContent || '').trim().replace(/\s+/g, ' ');
    if (txt && txt.length < 250 && !errors.includes(txt)) errors.push(txt);
  }
  const buttons = [];
  for (const el of deepAll(document, 'button, spl-button, input[type=submit], a[class*="button"]')) {
    if (!isVisible(el)) continue;
    const t = (el.innerText || el.textContent || el.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ');
    if (t) buttons.push({ tag: el.tagName.toLowerCase(), id: el.id || null, text: t.slice(0, 80), disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true' });
  }
  const bodyText = document.body ? (document.body.innerText || '') : '';
  return {
    url: location.href,
    title: document.title,
    viewport: [window.innerWidth, window.innerHeight],
    dom_required: req,
    dom_required_total: req.length,
    dom_required_empty: req.filter(x => !x.value || x.value === 'Select an option').length,
    invalid_visible: invalid,
    files,
    visible_errors: errors.slice(0, 40),
    buttons: buttons.slice(0, 60),
    resume_mentioned_in_body: /_Resume\.pdf|uploaded successfully|Resume.*\.pdf/i.test(bodyText),
  };
}
