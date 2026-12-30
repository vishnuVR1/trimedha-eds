const $ = (id) => document.getElementById(id);
const state = { path: '', requirement: '', target: '', designs: [], plan: null };
const designIds = () => state.designs.map((d) => d.id);

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c !== null));
  return node;
}

function say(text, isError = false) {
  $('message').textContent = text;
  $('message').className = isError ? 'error' : '';
}

async function api(path, body) {
  const res = await fetch(`/api/${path}`, body && {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join('. ') : data.detail;
    throw Object.assign(new Error(detail || `The server returned ${res.status}.`), { status: res.status });
  }
  return data;
}

/** Runs a task with every button locked, and shows how long it has been going. */
async function busy(text, task) {
  const buttons = [...document.querySelectorAll('button')].filter((b) => !b.disabled);
  buttons.forEach((b) => { b.disabled = true; });
  const start = Date.now();
  say(text);
  const timer = setInterval(() => say(`${text} ${Math.round((Date.now() - start) / 1000)}s`), 1000);
  try {
    const value = await task();
    say('');
    return value;
  } catch (err) {
    say(err instanceof TypeError ? 'Cannot reach the Trimedha server. Is it still running?' : err.message, true);
    return null;
  } finally {
    clearInterval(timer);
    buttons.forEach((b) => { b.disabled = false; });
  }
}

function contentTable(plan) {
  const columns = Math.max(...plan.rows.map((r) => r.cells.length));
  const title = plan.name.split('-').map((w) => w[0].toUpperCase() + w.slice(1)).join(' ');
  const body = el('tbody');
  plan.rows.forEach((row) => {
    body.append(el('tr', {}, ...row.cells.map((cell, i) => el(
      'td',
      { colSpan: i === row.cells.length - 1 ? columns - i : 1 },
      el('strong', { textContent: cell.label }),
      el('span', { textContent: `${cell.holds}${cell.required ? '' : ' (optional)'}` }),
    ))));
    if (row.repeat) {
      body.append(el('tr', { className: 'more' }, el('td', { colSpan: columns, textContent: 'Add as many of these rows as you need' })));
    }
  });
  const head = el('th', { colSpan: columns, textContent: plan.variant ? `${title} (${plan.variant})` : title });
  return el('div', { className: 'table-scroll' }, el('table', {}, el('thead', {}, el('tr', {}, head)), body));
}

const STATUS = { pass: 'Passed', fail: 'Failed', warn: 'Review', skip: 'Not run' };

function checkList(checks) {
  return el('ul', { className: 'checks' }, ...checks.map((c) => el(
    'li',
    {},
    el('b', { className: c.status, textContent: STATUS[c.status] }),
    el('div', {}, c.label, ...c.messages.map((m) => el('small', { textContent: m }))),
  )));
}

function blockReport(report) {
  const count = (status) => report.checks.filter((c) => c.status === status).length;
  const parts = [['fail', 'failed'], ['warn', 'to review'], ['skip', 'not run'], ['pass', 'passed']]
    .filter(([status]) => count(status))
    .map(([status, text]) => el('span', { className: status, textContent: `${count(status)} ${text}` }));
  const node = el('details', { className: 'block', open: count('fail') > 0 }, el('summary', {}, el('h3', { textContent: report.block }), ...parts), checkList(report.checks));
  const stress = report.checks.find((c) => c.id === 'stress');
  if (stress?.status === 'skip' && stress.messages[0].includes('Paste sample')) {
    const id = `sample-${report.block}`;
    const area = el('textarea', { id, rows: 5, required: true, placeholder: `<div class="${report.block}">\n  <div><div>First cell</div><div>Second cell</div></div>\n</div>` });
    node.append(el(
      'form',
      { onsubmit: async (e) => {
        e.preventDefault();
        const next = await busy(`Checking ${report.block}…`, () => api('check', { path: state.path, block: report.block, sample: area.value }));
        if (next) { const fresh = blockReport(next); fresh.open = true; node.replaceWith(fresh); }
      } },
      el('label', { htmlFor: id, textContent: 'Sample content, as in the page source before the block loads' }),
      area,
      el('button', { textContent: 'Test with this content' }),
    ));
  }
  return node;
}

/** Checks every block in the project, one at a time, without using an AI model. */
async function checkBlocks(blocks) {
  $('plan').replaceChildren();
  $('draft').replaceChildren();
  const title = el('h2', { textContent: 'Checking your blocks' });
  const list = el('div');
  $('health').replaceChildren(el('div', { className: 'sheet' }, title, el('p', { textContent: 'Each block runs in a real browser with empty fields, no items, many items and long words. No AI is used.' }), list));
  const reports = [];
  const done = await busy('Checking blocks…', () => blocks.reduce((queue, name, i) => queue.then(async () => {
    title.textContent = `Checking ${name}, ${i + 1} of ${blocks.length}`;
    const report = await api('check', { path: state.path, block: name });
    reports.push(report);
    list.append(blockReport(report));
  }), Promise.resolve()).then(() => true));
  const failing = reports.filter((r) => r.checks.some((c) => c.status === 'fail')).length;
  if (!done) title.textContent = `Stopped after ${reports.length} of ${blocks.length} blocks`;
  else title.textContent = failing ? `${failing} of ${blocks.length} blocks have problems` : `No failures in ${blocks.length} blocks`;
  const rank = (r) => ['fail', 'warn'].findIndex((s) => r.checks.some((c) => c.status === s));
  const order = (r) => (rank(r) < 0 ? 2 : rank(r));
  const nodes = [...list.children];
  list.append(...reports.map((r, i) => [order(r), i]).sort((a, b) => a[0] - b[0] || a[1] - b[1]).map(([, i]) => nodes[i]));
}

function showDraft(run) {
  const { plan, files, checks } = run;
  const failed = checks.filter((c) => c.status === 'fail').length;
  const skipped = checks.filter((c) => c.status === 'skip').length;
  const repaired = run.attempts.length - 1;
  let title = failed ? `${failed} check${failed > 1 ? 's' : ''} still failing` : 'The draft is ready to review';
  if (!failed && skipped) title = `No failures, but ${skipped} check${skipped > 1 ? 's' : ''} did not run`;

  const history = el('ul', { className: 'plain' });
  run.attempts.filter((a) => a.failed.length).forEach((a) => a.failed.forEach((f) => {
    history.append(el('li', { textContent: `Draft ${a.number}, ${f.label}: ${f.messages.slice(0, 3).join(' ')}` }));
  }));

  const list = checkList(checks);

  const views = {
    Desktop: () => preview(''),
    Mobile: () => preview('mobile'),
    [`${plan.name}.js`]: () => el('pre', { textContent: files.js, tabIndex: 0 }),
    [`${plan.name}.css`]: () => el('pre', { textContent: files.css, tabIndex: 0 }),
    'Sample content': () => el('pre', { textContent: files.html, tabIndex: 0 }),
  };
  if (state.designs.length) views['Compare with design'] = compare;
  if (run.diff) views['Changes to existing block'] = () => el('pre', { textContent: run.diff, tabIndex: 0 });
  function compare() {
    return el(
      'div',
      { className: 'compare' },
      el('p', { textContent: 'Compare these yourself. The checks do not measure how closely the block matches the design.' }),
      ...state.designs.map((d) => el('div', {}, el('h4', { textContent: `Design: ${d.name}` }), el('img', { src: `/design/${d.id}`, alt: `Design ${d.name}` }))),
      el('div', {}, el('h4', { textContent: 'Draft' }), preview('')),
    );
  }
  function preview(className) {
    const frame = el('iframe', { className, title: `${plan.name} preview`, src: `/preview/${run.run_id}/page.html` });
    frame.setAttribute('sandbox', 'allow-scripts');
    return el('div', { className: 'frame' }, frame);
  }

  const panel = el('div', { id: 'panel' });
  panel.setAttribute('role', 'tabpanel');
  const tabs = el('div');
  tabs.setAttribute('role', 'tablist');
  tabs.setAttribute('aria-label', 'Draft views');
  const select = (tab) => {
    [...tabs.children].forEach((t) => {
      t.setAttribute('aria-selected', t === tab);
      t.tabIndex = t === tab ? 0 : -1;
    });
    panel.setAttribute('aria-label', tab.textContent);
    panel.replaceChildren(views[tab.textContent]());
  };
  Object.keys(views).forEach((name) => {
    const tab = el('button', { type: 'button', textContent: name, onclick: () => select(tab) });
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-controls', 'panel');
    tabs.append(tab);
  });
  tabs.addEventListener('keydown', (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    const all = [...tabs.children];
    const next = all[(all.indexOf(document.activeElement) + step + all.length) % all.length];
    next.focus();
    select(next);
  });

  const save = el('button', {
    className: 'main',
    textContent: run.diff ? 'Replace files in project' : 'Save to project',
    onclick: async () => {
      if (run.diff && !window.confirm(`Replace the current files in blocks/${plan.name}?`)) return;
      const done = await busy('Saving…', () => api('save', { run_id: run.run_id, replace: Boolean(run.diff) }));
      if (done) note.textContent = `Saved ${done.saved.join(' and ')}. Review the change in Git before you commit.`;
    },
  });
  const note = el('span', { className: 'quiet', textContent: failed ? 'You can save it, but fix the failures first.' : '' });

  $('draft').replaceChildren(el(
    'div',
    { className: 'sheet' },
    el('h2', { textContent: title }),
    repaired ? el('p', { textContent: `${run.attempts.length} drafts were written. These problems were sent back to the model:` }) : null,
    repaired ? history : null,
    el('h3', { textContent: 'Checks' }),
    list,
    plan.criteria.length ? el('h3', { textContent: 'Check these by hand' }) : null,
    el('ul', { className: 'plain' }, ...plan.criteria.map((c) => el('li', { textContent: c }))),
    tabs,
    panel,
    el('div', { className: 'actions' }, save, note),
  ));
  select(tabs.firstElementChild);
  $('draft').scrollIntoView({ block: 'start' });
}

function showPlan(plan) {
  state.plan = plan;
  $('health').replaceChildren();
  $('draft').replaceChildren();
  const title = {
    new: 'New block',
    variant: `Extend ${plan.name} with a variant`,
    reuse: `Use the existing ${plan.name} block`,
    change: `Change the ${plan.name} block`,
  }[plan.decision];
  const feedback = el('input', { id: 'feedback', placeholder: 'Make the photo optional' });
  const change = el(
    'form',
    { onsubmit: async (e) => {
      e.preventDefault();
      if (!feedback.value.trim()) return;
      const next = await busy('Changing the content model…', () => api('plan', {
        path: state.path, requirement: state.requirement, previous: plan, feedback: feedback.value, target: state.target, design_ids: designIds(),
      }));
      if (next) showPlan(next);
    } },
    el('label', { htmlFor: 'feedback', textContent: 'Ask for a change' }),
    el('div', { className: 'inline' }, feedback, el('button', { textContent: 'Update' })),
  );
  $('plan').replaceChildren(el(
    'div',
    { className: 'sheet' },
    el('h2', { textContent: title }),
    el('p', { textContent: plan.reason }),
    ['change', 'variant'].includes(plan.decision) ? el('p', {
      className: `impact ${plan.content_impact}`,
      textContent: {
        none: 'Existing pages: the model expects no edits.',
        additive: 'Existing pages: the model expects them to keep working. Authors get new optional content.',
        breaking: 'Existing pages: the model expects authors will have to edit pages that already use this block.',
      }[plan.content_impact],
    }) : null,
    plan.rows.length ? contentTable(plan) : null,
    plan.criteria.length ? el('h3', { textContent: 'Done when' }) : null,
    el('ul', { className: 'plain' }, ...plan.criteria.map((c) => el('li', { textContent: c }))),
    plan.assumptions.length ? el('h3', { textContent: 'Decided for you' }) : null,
    el('ul', { className: 'plain' }, ...plan.assumptions.map((a) => el('li', { textContent: a }))),
    change,
    plan.decision === 'reuse' ? null : el('div', { className: 'actions' }, el('button', {
      className: 'main',
      textContent: 'Approve and write the block',
      onclick: async () => {
        const run = await busy('Writing and checking the block…', () => api('generate', {
          path: state.path, requirement: state.requirement, plan, design_ids: designIds(),
        }));
        if (run) showDraft(run);
      },
    })),
  ));
}

$('project-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const info = await busy('Scanning…', () => api('scan', { path: $('path').value }));
  $('plan-form').querySelector('button.main').disabled = !info;
  $('plan').replaceChildren();
  $('draft').replaceChildren();
  $('health').replaceChildren();
  if (!info) { $('inventory').replaceChildren(); return; }
  state.path = info.path;
  $('target').replaceChildren(
    el('option', { value: '', textContent: 'A new block' }),
    ...info.blocks.filter((b) => b.editable).map((b) => el('option', { value: b.name, textContent: `Existing block: ${b.name}` })),
  );
  $('target').dispatchEvent(new Event('change'));
  const helpers = Object.values(info.helpers).flat().length;
  $('inventory').replaceChildren(
    el('p', { textContent: `${info.blocks.length} blocks: ${info.blocks.map((b) => b.name).join(', ')}` }),
    el('p', { className: 'quiet', textContent: `${Object.keys(info.variables).length} CSS variables, ${helpers} helpers, ${info.has_rules ? 'AGENTS.md found' : 'no AGENTS.md'}, ${info.editor ? 'Universal Editor' : 'document'} authoring` }),
    el('button', { type: 'button', textContent: 'Check these blocks', onclick: () => checkBlocks(info.blocks.map((b) => b.name)) }),
    info.tools.eslint && info.tools.stylelint ? '' : el('p', { textContent: 'Linters are not installed in this project. Run npm install there to turn those checks on.' }),
  );
});

$('plan-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  state.requirement = $('requirement').value;
  state.target = $('target').value;
  const plan = await busy('Drafting the content model…', () => api('plan', {
    path: state.path, requirement: state.requirement, target: state.target, design_ids: designIds(),
  }));
  if (plan) showPlan(plan);
});

$('target').addEventListener('change', () => {
  const name = $('target').value;
  $('requirement-label').textContent = name ? `User story for ${name}` : 'What should the block do?';
  $('requirement').placeholder = name
    ? 'As a visitor, I want to filter the cards by topic, so that I find what I need faster.'
    : 'Show customer quotes with a photo, name and job title. Three across on desktop, one on mobile.';
});

function showDesigns() {
  $('designs').replaceChildren(...state.designs.map((d) => el(
    'li',
    {},
    el('img', { src: `/design/${d.id}`, alt: '' }),
    el(
      'div',
      {},
      el('strong', { textContent: d.name }),
      el('div', { className: 'quiet', textContent: d.source === 'figma' ? `${d.layers} layers read${d.cached ? ', saved copy' : ''}` : 'Screenshot, sizes will be estimated' }),
      el('button', { type: 'button', textContent: 'Remove', onclick: () => { state.designs = state.designs.filter((x) => x !== d); showDesigns(); } }),
      d.cached ? el('button', { type: 'button', textContent: 'Load again', onclick: () => addFigma(d.url, true, d) }) : null,
    ),
  )));
}

function addDesign(design, replaces) {
  state.designs = state.designs.filter((d) => d !== replaces && d.id !== design.id);
  state.designs.push(design);
  showDesigns();
}

function hasRoom() {
  if (state.designs.length < 3) return true;
  say('Three designs is the limit. Remove one first.', true);
  return false;
}

async function addFigma(url, refresh = false, replaces = null) {
  if (!state.path) { say('Scan a project first, so colors can be matched to its variables.', true); return; }
  if (!replaces && !hasRoom()) return;
  const design = await busy('Loading the Figma frame…', () => api('design/figma', { path: state.path, url, refresh }));
  if (design) { addDesign({ ...design, url }, replaces); $('figma').value = ''; }
}

/** Large screenshots are scaled down here, because models shrink them anyway. */
async function addScreenshot(file) {
  if (!hasRoom()) return;
  const design = await busy('Adding the screenshot…', async () => {
    const bitmap = await createImageBitmap(file).catch(() => { throw new Error('That file is not a readable image.'); });
    const scale = Math.min(1, 1568 / Math.max(bitmap.width, bitmap.height));
    const canvas = el('canvas', { width: Math.max(1, Math.round(bitmap.width * scale)), height: Math.max(1, Math.round(bitmap.height * scale)) });
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    return api('design/screenshot', { name: file.name, data: canvas.toDataURL('image/jpeg', 0.92).split(',')[1] });
  });
  if (design) addDesign(design);
}

$('figma-add').addEventListener('click', () => { if ($('figma').value.trim()) addFigma($('figma').value); });
$('figma').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') { e.preventDefault(); $('figma-add').click(); }
});
async function addAll(files) {
  // One at a time, so the limit and the status message stay correct.
  await [...files].reduce((queue, file) => queue.then(() => addScreenshot(file)), Promise.resolve());
}
$('shots').addEventListener('change', async (e) => { await addAll(e.target.files); e.target.value = ''; });
document.addEventListener('paste', (e) => {
  const files = [...e.clipboardData.files].filter((f) => f.type.startsWith('image/'));
  if (files.length) { e.preventDefault(); addAll(files); }
});

api('health').then((h) => { $('model').textContent = h.model; }).catch(() => say('Cannot reach the Trimedha server.', true));
