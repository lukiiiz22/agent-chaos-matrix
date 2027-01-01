'use strict';
const $ = (id) => document.getElementById(id);
const { reports, mode, catalog } = JSON.parse($('payload').textContent);
const live = mode === 'live',
  demo = mode === 'demo';
const kinds = ['pass', 'violation', 'degraded', 'unreached', 'error'];
const statusName = {
  pass: 'Pass',
  violation: 'Violation',
  degraded: 'Safe fallback',
  unreached: 'Unreached',
  error: 'Inconclusive',
};
const symbols = { pass: '✓', violation: '×', degraded: '↘', unreached: '–', error: '!' };
const labels = {
  fixed: 'Fixed',
  regressed: 'Regressed',
  unchanged: 'Unchanged',
  persistent: 'Both failed',
  inconclusive: 'Inconclusive',
  partial: 'Partial coverage',
  single: 'Single version',
  degraded: 'Fallback',
  restored: 'Restored',
};
const recovery = (r) => r.schema === 'agent-chaos-matrix/recovery/v1';
const historical = demo ? reports.find((r) => recovery(r) && r.example === 'langgraph-rollback') : null;
const pretty = (s) =>
  s
    .split(/[-_]/)
    .join(' ')
    .replace(/^./, (c) => c.toUpperCase());
const join = (items) => items.map(pretty).join(' + ') || 'Clean control';
const versions = (r) => (r.paired ? ['baseline', 'candidate'] : ['candidate']);
const runLabel = (r) =>
  recovery(r) ? r.label || 'Checkpoint recovery' : pretty(r.suite) + (r.reduction ? ' · Reduction' : '');
const shortDate = (r) =>
  r.created
    ? new Date(r.created).toLocaleString(undefined, {
        month: 'short',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      })
    : '';
let report, view, scenario, side, selected, toastTimer, pollTimer;
function h(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== null && text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function button(text, fn, cls) {
  const b = h('button', text, cls);
  b.type = 'button';
  b.onclick = fn;
  return b;
}
function verdict(s) {
  const v = h('span', statusName[s] || s, 'verdict');
  if (kinds.includes(s)) v.classList.add(s);
  return v;
}
function pressed(el, state) {
  el.setAttribute('aria-pressed', String(state));
}
function toast(text) {
  clearTimeout(toastTimer);
  $('toast').textContent = text;
  $('toast').hidden = false;
  toastTimer = setTimeout(() => ($('toast').hidden = true), 3500);
}
async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast('Copied');
  } catch {
    const box = h('textarea');
    box.value = text;
    box.readOnly = true;
    const host = $('setup').open ? $('setup') : document.body;
    host.append(box);
    box.select();
    let copied = false;
    try {
      copied = document.execCommand('copy');
    } catch {}
    box.remove();
    if (copied) toast('Copied');
    else window.prompt('Copy this command', text);
  }
}
function table(headers, rows) {
  const t = h('table'),
    tr = h('tr'),
    head = h('thead'),
    body = h('tbody');
  headers.forEach((name) => tr.append(h('th', name)));
  head.append(tr);
  rows.forEach((row) => {
    const line = h('tr');
    if (row.selected) line.className = 'selected';
    row.forEach((item) => {
      const cell = h('td');
      if (item instanceof Node) cell.append(item);
      else cell.textContent = item;
      line.append(cell);
    });
    body.append(line);
  });
  t.append(head, body);
  return t;
}
function listTrace(events) {
  const list = h('ol', null, 'trace');
  for (const e of events) {
    const marked = e.fault || e.kind === 'kill' || (e.kind === 'bind' && e.source !== e.name);
    const row = h('li', null, marked ? 'flag' : '');
    const id = e.step ? String(e.step).padStart(2, '0') + '  ' : '';
    const name = e.source && e.source !== e.name ? e.source + ' → ' + e.name : e.name;
    row.append(h('b', id + name));
    const desc = [e.op, e.outcome || e.kind, e.receipt ? '#' + e.receipt : '']
      .filter(Boolean)
      .join(' · ');
    row.append(h('span', desc));
    if (e.fault) row.append(h('small', pretty(e.fault), 'signal'));
    if (e.step)
      row.append(
        h('small', e.elapsed_ms + ' ms total' + (e.tokens ? ' · ' + e.tokens + ' tokens' : '')),
      );
    list.append(row);
  }
  return list;
}
function addTrace(host, title, branches, showRaw = false) {
  const item = h('details');
  item.append(h('summary', title));
  const pair = h('div', null, branches.length === 1 ? 'pair one' : 'pair');
  branches.forEach(([label, run]) => {
    const col = h('div');
    col.append(h('h3', label), listTrace(run.events));
    if (showRaw)
      col.append(h('pre', JSON.stringify({ effects: run.effects, result: run.result }, null, 2)));
    pair.append(col);
  });
  item.append(pair);
  host.append(item);
}
function selectTab(name) {
  view = name;
  $('intro').hidden = true;
  const section =
    demo && name === 'workspace' && report?.reduction
      ? 'shrink'
      : demo && name === 'workspace' && report?.suite === 'mcp-review'
        ? 'mcp'
        : name;
  ['workspace', 'shrink', 'mcp', 'recovery', 'history'].forEach((id) => pressed($(id), id === section));
  $('shrink').hidden = !demo || !reports.some((r) => r.reduction);
  $('mcp').hidden = !demo || !reports.some((r) => r.suite === 'mcp-review');
  $('dashboard').hidden = name !== 'workspace' || !report || recovery(report);
  $('historyView').hidden = name !== 'history';
  $('recoveryView').hidden = name !== 'recovery';
  $('empty').hidden = report || name !== 'workspace';
  $('recovery').hidden = !reports.some(recovery);
  $('workspace').hidden = reports.length > 0 && !reports.some((r) => !recovery(r)) && !live;
  $('download').hidden = !report || name === 'history';
  $('kicker').textContent = live
    ? 'Local workbench'
    : demo
      ? 'Recorded experiment · Synthetic data'
      : 'Offline report';
  $('foot').textContent = live
    ? 'Running on this computer. Trusted adapters only.'
    : 'No data is sent to a server.';
  $('errors').replaceChildren();
  if (name === 'history') return historyView();
  if (!report) {
    $('title').textContent = pretty(catalog.name);
    $('summary').textContent = 'Ready to test ' + catalog.scenarios.length + ' configured scenarios.';
    return;
  }
  $('title').textContent = runLabel(report);
  for (const issue of report.errors || report.issues || [])
    $('errors').append(h('p', typeof issue === 'string' ? issue : [issue.code, issue.detail].join(' ')));
  if (name === 'recovery') return showRecovery();
  if (demo && report.suite === 'mcp-review') {
    $('title').textContent = 'Can a stale MCP result trigger a publish?';
    $('intro').textContent =
      'Pydantic AI calls an in-memory MCP server. The candidate defers release when the document version is stale or missing.';
    $('intro').hidden = false;
  }
  if (demo && report.reduction && report.suite === 'field-service') {
    $('title').textContent = 'Which two faults caused a double booking?';
    $('intro').textContent =
      'Seven faults were active. The reducer replayed subsets to isolate one repeatable failure.';
    $('intro').hidden = false;
  }
  const trials = report.trials;
  const fixes = trials.filter((t) => t.change === 'fixed').length;
  const breaks = trials.filter((t) => t.candidate.status === 'violation').length;
  const partial = trials.filter((t) => t.candidate.missed.length || t.baseline?.missed.length).length;
  $('summary').textContent = [
    trials.length + ' trials',
    report.paired ? fixes + ' fixed' : null,
    breaks + ' candidate violations',
    partial + ' partially exercised',
    report.exit_code === 2 ? 'Inconclusive' : null,
  ]
    .filter(Boolean)
    .join('   ·   ');
  $('revisions').hidden = !report.paired;
  const red = report.reduction,
    promotion = $('reduction');
  promotion.hidden = !red;
  promotion.replaceChildren();
  if (red) {
    promotion.append(
      h('h2', red.original.length + ' faults → ' + red.reduced.length + ' · ' + pretty(red.code)),
    );
    const actions = h('div', null, 'row');
    for (const [name, ids] of [
      ['Original', red.original],
      ['Reduced', red.reduced],
    ]) {
      actions.append(
        button(name + ' (' + ids.length + ')', () =>
          chooseTrial(report.trials.find((t) => t.faults.join(',') === ids.join(','))),
        ),
      );
    }
    promotion.append(actions);
    const bound = {
      'all-subsets': 'All proper subsets checked.',
      'one-removal': 'Every one-fault removal checked.',
      unresolved: 'Unreached faults prevent a minimality claim.',
      budget: 'Budget reached. Minimality is unknown.',
    };
    promotion.append(
      h('p', red.checks + ' sets checked for the same symptom. ' + bound[red.proof], 'dim'),
    );
  }
  chooseCase(scenario || report.scenarios[0].id);
}
function chooseReport(r) {
  report = r;
  side = r?.paired ? 'baseline' : 'candidate';
  selected = null;
  scenario = null;
  $('filter').value = 'all';
  selectTab(r && recovery(r) ? 'recovery' : 'workspace');
}
function caseTrials() {
  return report.trials.filter((t) => t.case === scenario);
}
function caseInfo() {
  return report.scenarios.find((s) => s.id === scenario);
}
function chooseCase(id) {
  scenario = id;
  if (demo && report.suite === 'release-check') {
    const headings = {
      dispatch: [
        'What makes this agent ship twice?',
        'Stale routing and a lost receipt are safe in isolation. Together they cause a second shipment.',
      ],
      support: [
        'Can the agent trust its sources?',
        'An old revision or a missing document should send the request to review.',
      ],
      handoff: [
        'Did the agent publish the approved draft?',
        'Test whether a changed document or a redelivered message can escape review.',
      ],
      budget: [
        'How much does one more retry cost?',
        'Keep a retry inside the 350 ms virtual deadline and the 200-token budget.',
      ],
    };
    if (Object.hasOwn(headings, id)) {
      $('title').textContent = headings[id][0];
      $('intro').textContent = headings[id][1];
      $('intro').hidden = false;
    }
  }
  const trials = caseTrials();
  const entry =
    trials.find((t) => report.reduction && t.faults.join(',') === report.reduction.reduced.join(',')) ||
    trials.find((t) => t.minimal[side] && t.faults.length > 1) ||
    trials.find((t) => t.minimal[side]) ||
    trials.find((t) => t[side].status === 'violation') ||
    trials.find((t) => t.change === 'fixed') ||
    trials.find((t) => t.faults.length) ||
    trials[0];
  $('cases').replaceChildren();
  report.scenarios.forEach((s) => {
    const b = button(
      pretty(s.id),
      () => {
        $('filter').value = 'all';
        chooseCase(s.id);
      },
      'case',
    );
    b.append(h('small', report.trials.filter((t) => t.case === s.id).length));
    pressed(b, id === s.id);
    $('cases').append(b);
  });
  chooseTrial(entry);
}
function chooseTrial(t) {
  selected = t;
  pressed($('baseline'), side === 'baseline');
  pressed($('candidate'), side === 'candidate');
  paintMatrix();
  paintDetail();
  paintRows();
}
function paintReduction() {
  const grid = $('matrix'),
    items = caseInfo().faults;
  const proof = report.reduction;
  grid.style.gridTemplateColumns = 'minmax(0,1fr)';
  grid.replaceChildren();
  $('coverage').textContent = proof.checks + ' sets evaluated';
  const sequence = caseTrials().filter(
    (t) =>
      t.faults.length &&
      t[proof.side].findings.some(
        (f) =>
          f.code === proof.code &&
          (!proof.site || t[proof.side].events[f.step - 1]?.name === proof.site),
      ) &&
      !t[proof.side].missed.length,
  );
  const path = [];
  for (const t of sequence) {
    if (!path.length || t.faults.length < path[path.length - 1].faults.length) path.push(t);
  }
  function pattern(el, t) {
    const track = h('div', null, 'blocks');
    for (const [i, f] of items.entries()) {
      const active = t.faults.includes(f.id);
      const b = h('span', active ? i + 1 : '·', 'block' + (active ? ' on' : ''));
      b.title = pretty(f.id);
      track.append(b);
    }
    el.append(track);
  }
  for (const row of path) {
    const b = button(null, () => chooseTrial(row), 'shrinkRow ' + row[side].status);
    b.setAttribute('aria-label', join(row.faults) + ' · ' + statusName[row[side].status]);
    pressed(b, row === selected);
    b.append(h('span', row.faults.length + ' active', 'mono'));
    pattern(b, row);
    b.append(h('span', symbols[row[side].status], 'mark'));
    grid.append(b);
  }
  const legend = $('legend');
  legend.replaceChildren();
  for (const [i, f] of items.entries()) {
    const el = h('span', null, 'mapLabel');
    el.append(h('b', i + 1, proof.reduced.includes(f.id) ? 'retained' : ''), h('span', pretty(f.id)));
    legend.append(el);
  }
  $('matrixNote').textContent =
    'Only smaller sets reproducing the original symptom appear here. The full trial list below includes discarded probes.';
}

function paintMatrix() {
  $('panelTitle').textContent = report.reduction ? 'Reduction trace' : 'Fault matrix';
  if (report.reduction) {
    paintReduction();
    return;
  }
  const current = caseInfo(),
    faults = current.faults,
    list = caseTrials();
  const found = new Set(list.flatMap((t) => t[side].fired));
  $('coverage').textContent = found.size + '/' + faults.length + ' faults reached';
  const grid = $('matrix');
  grid.style.gridTemplateColumns = 'minmax(112px,1.95fr) repeat(' + faults.length + ',minmax(39px,1fr))';
  grid.replaceChildren(h('div', 'Fault / site', 'axis label'));
  function axis(idx, header) {
    const f = faults[idx];
    const node = h('div', null, 'axis' + (header ? '' : ' label'));
    node.append(h('span', String(idx + 1).padStart(2, '0'), 'colnum'));
    if (selected?.faults.includes(f.id)) node.classList.add('focus');
    if (!header) {
      const info = h('div');
      info.append(h('strong', pretty(f.id)), h('span', f.target + ' · #' + f.at, 'target'));
      node.append(info);
    }
    node.dataset.axis = String(idx);
    return node;
  }
  faults.forEach((_, i) => grid.append(axis(i, true)));
  const active = new Set();
  const lookup = new Map(list.map((t) => [t.faults.join(','), t]));
  faults.forEach((left, i) => {
    grid.append(axis(i, false));
    faults.forEach((right, j) => {
      const banned = i !== j && left.target === right.target && left.at === right.at;
      const ids = i === j ? [left.id] : i < j ? [left.id, right.id] : [right.id, left.id];
      const t = lookup.get(ids.join(','));
      const status = t?.[side].status;
      if (status) active.add(status);
      const hint =
        join(ids) +
        ' · ' +
        (banned ? 'Conflicting changes to the same call' : statusName[status] || 'Not tested');
      const b = button(
        symbols[status] || '',
        () => {
          chooseTrial(t);
          const next = grid.querySelector('[data-cell="' + i + '-' + j + '"]');
          next?.focus({ preventScroll: true });
          if (window.innerWidth <= 940) $('detail').scrollIntoView({ block: 'nearest' });
        },
        'cell ' + (banned ? 'banned' : status || 'none') + (i === j ? ' diagonal' : ''),
      );
      b.disabled = !t;
      b.title = hint;
      b.dataset.cell = i + '-' + j;
      b.setAttribute('aria-label', hint);
      pressed(b, Boolean(t && t === selected && i <= j));
      function highlight(on) {
        grid.querySelectorAll('[data-axis]').forEach((el) => {
          const idx = Number(el.dataset.axis);
          el.classList.toggle(
            'focus',
            on ? idx === i || idx === j : Boolean(selected?.faults.includes(faults[idx].id)),
          );
        });
      }
      b.onmouseenter = () => highlight(true);
      b.onmouseleave = () => highlight(false);
      grid.append(b);
    });
  });
  $('legend').replaceChildren();
  for (const status of kinds)
    if (active.has(status)) {
      const token = h('span', null, 'key ' + status);
      token.append(h('b', symbols[status]), h('span', statusName[status]));
      $('legend').append(token);
    }
  const note =
    'Diagonal cells test one fault. Other cells test pairs. Stripes indicate conflicting faults. Blank cells were not tested.';
  $('matrixNote').textContent =
    note +
    (report.depth > 2 ? ' Larger sets are in the table below.' : '') +
    (report.depth === 1 ? ' Pairs were not requested.' : '');
}
function lane(title, obs, status, issues) {
  const box = h('section', null, 'lane ' + status);
  box.append(h('h3', title), verdict(status));
  const tokens = h('div', null, 'row chips');
  if (!obs.writes.length) tokens.append(h('span', 'No writes', 'fine'));
  obs.writes.forEach((item, i) => {
    const extra = issues.some(
      (x) =>
        x.code === 'extra-write' &&
        (x.step
          ? obs.events.find((e) => e.step === x.step)?.receipt === i + 1
          : i === obs.writes.length - 1),
    );
    tokens.append(h('span', '#' + (i + 1) + ' ' + item, 'chip' + (extra ? ' incident' : '')));
  });
  box.append(tokens);
  if (obs.metrics)
    box.append(
      h(
        'div',
        obs.metrics.calls +
          ' calls · ' +
          obs.metrics.elapsed_ms +
          ' ms · ' +
          obs.metrics.tokens +
          ' tokens',
        'metric',
      ),
    );
  const hints = issues.map((x) => x.detail || x.code);
  if (obs.missed?.length) hints.push('Unreached: ' + obs.missed.map(pretty).join(', '));
  if (hints.length) box.append(h('div', hints.join(' · '), 'hint'));
  return box;
}
function flags(t) {
  return (
    (t.faults.length > 3 ? '--reduce ' : '') +
    '--case ' +
    t.case +
    (t.faults.length ? ' --faults ' + t.faults.join(',') : '')
  );
}
function paintDetail() {
  const host = $('detail'),
    t = selected;
  host.replaceChildren();
  if (!t) {
    host.append(h('h2', 'No trial reached'));
    return;
  }
  const top = h('div', null, 'line top');
  const sides = versions(report);
  const isMinimal = sides.filter((k) => t.minimal[k]);
  top.append(
    h(
      'div',
      isMinimal.length
        ? 'Minimal failure · ' + isMinimal.map(pretty).join(' & ')
        : t.faults.length
          ? 'Selected trial'
          : 'Reference run',
      'kicker',
    ),
    h(
      'div',
      t.change === 'fixed' ? 'Fixed in candidate' : labels[t.change],
      t.change === 'fixed' ? 'verdict pass' : 'fine',
    ),
  );
  host.append(top, h('h2', join(t.faults)));
  const rules = t.faults.map((id) => caseInfo().faults.find((f) => f.id === id));
  const hint = rules
    .map((f) => pretty(f.kind) + ' at ' + f.target + ' #' + f.at + (f.ms ? ' (' + f.ms + ' ms)' : ''))
    .join(' · ');
  host.append(
    h('p', hint || 'No injected faults. The outcome must match the primary contract twice.', 'finding'),
  );
  const pair = h('div', null, 'pair' + (!t.baseline ? ' one' : ''));
  for (const key of sides) pair.append(lane(pretty(key), t[key], t[key].status, t[key].findings));
  host.append(pair);
  const proof = h('div', null, 'proof');
  if (t.faults.length) {
    const related = caseTrials().filter(
      (row) => row.faults.length < t.faults.length && row.faults.every((f) => t.faults.includes(f)),
    );
    proof.append(
      h(
        'div',
        isMinimal.includes(side)
          ? 'Every smaller set stayed within contract'
          : 'Smaller sets · ' + pretty(side),
        'fine',
      ),
    );
    const links = h('div', null, 'row');
    for (const v of related) {
      const b = button(symbols[v[side].status] + ' ' + join(v.faults), () => chooseTrial(v));
      b.title = statusName[v[side].status];
      links.append(b);
    }
    proof.append(links);
  }
  const controls = h('div', null, 'btnrow');
  if (t.faults.length) {
    controls.append(button('Copy replay flags', () => copy(flags(t))));
    if (live && catalog.name === report.suite)
      controls.append(button('Rerun selection', () => configure(t), 'primary'));
  }
  proof.append(controls);
  host.append(proof);
  addTrace(
    host,
    'Event trace',
    sides.map((k) => [pretty(k), t[k]]),
  );
  const contract = h('details'),
    info = caseInfo();
  contract.append(
    h('summary', 'Contract & limits'),
    h(
      'pre',
      JSON.stringify(
        {
          expected_writes: info.writes,
          allowable_fallbacks: info.fallbacks,
          required_approvals: info.approvals,
          limits: info.limits,
        },
        null,
        2,
      ),
    ),
  );
  host.append(contract);
  host.classList.remove('reveal');
  void host.offsetWidth;
  host.classList.add('reveal');
}
function paintRows() {
  const rows = [];
  const filter = $('filter').value;
  for (const t of caseTrials()) {
    const visible =
      filter === 'all' ||
      (filter === 'minimal' && Object.values(t.minimal).some(Boolean)) ||
      (filter === 'changed' && ['fixed', 'regressed'].includes(t.change)) ||
      (filter === 'violation' && t[side].status === 'violation') ||
      (filter === 'partial' && versions(report).some((k) => t[k].missed.length));
    if (!visible) continue;
    const row = [
      button(join(t.faults), () => {
        chooseTrial(t);
        $('detail').scrollIntoView({ block: 'nearest' });
      }),
    ];
    if (t.baseline) row.push(verdict(t.baseline.status));
    row.push(verdict(t.candidate.status));
    if (t.baseline) row.push(labels[t.change]);
    row.selected = t === selected;
    rows.push(row);
  }
  $('listTitle').textContent =
    pretty(scenario) + ' · ' + rows.length + ' ' + (rows.length === 1 ? 'trial' : 'trials');
  $('rows').replaceChildren(
    rows.length
      ? table(
          report.paired ? ['Faults', 'Baseline', 'Candidate', 'Change'] : ['Faults', 'Candidate'],
          rows,
        )
      : h('p', 'No matching trials.', 'dim'),
  );
}
function historyView() {
  $('title').textContent = 'Experiment history';
  $('summary').textContent = live
    ? 'Stored on this machine. Open a report to compare its revisions.'
    : 'Open a local report to inspect it in this tab. Files stay on this device.';
  const rows = reports.map((r) => {
    const n = r.trials.length;
    const issues = r.trials.filter((t) =>
      recovery(r) ? !['match', 'repaired'].includes(t.status) : t.candidate.status === 'violation',
    ).length;
    const status = ['pass', 'violation', 'error'][r.exit_code];
    return [
      button(runLabel(r), () => chooseReport(r)),
      shortDate(r) || 'Local',
      String(n),
      String(issues),
      verdict(status),
    ];
  });
  $('runs').replaceChildren(
    rows.length
      ? table(['Suite', 'Time', 'Trials', 'Failed', 'Verdict'], rows)
      : h('p', 'No reports in this workspace.', 'fine'),
  );
}
function recoveryBranch(name, obs, trial) {
  const verdictCode = obs.issues.length
    ? trial.status === 'inconclusive'
      ? 'error'
      : 'violation'
    : 'pass';
  const annotated = obs.issues.map((issue) => ({
    ...issue,
    detail:
      issue.code === 'extra-write'
        ? 'The simulated service committed an extra write.'
        : [issue.code, issue.path, issue.detail].filter(Boolean).join(' · '),
  }));
  const runtime = obs.versions?.langgraph;
  const title = pretty(name) + (runtime ? ' · LangGraph ' + runtime : '');
  const panel = lane(title, obs, verdictCode, annotated);
  const count = obs.events.filter((e) => e.kind === 'commit').length;
  const before = trial.prefix.filter((e) => e.kind === 'commit').length;
  const details = h('div', null, 'commitSummary');
  details.append(h('span', before + ' before restart'), h('strong', count + ' after restart'));
  panel.querySelector('.chips').before(details);
  const env = obs.versions || {};
  const names = { python: 'Python', 'langgraph-checkpoint-sqlite': 'SQLite saver', sqlite: 'SQLite' };
  const values = Object.entries(names)
    .filter(([k]) => env[k])
    .map(([k, title]) => title + ' ' + env[k]);
  if (values.length) panel.append(h('p', values.join(' · '), 'metric'));
  return panel;
}
function showRecovery() {
  const host = $('recoveryView');
  host.replaceChildren();
  const records = reports.filter(recovery);
  const recorded = report === historical;
  const numSchedules = new Set(report.trials.map((t) => JSON.stringify(t.schedule))).size;
  const count = (n, name) => n + ' ' + name + (n === 1 ? '' : 's');
  const fails = report.trials.filter((t) => t.status === 'regression');
  const totals = [count(numSchedules, 'crash schedule')];
  if (report.repeat > 1) {
    totals.push(fails.length + ' of ' + report.trials.length + ' trials regressed');
  } else {
    totals.push(count(fails.length, 'regression'));
  }
  const unverified = report.trials.filter((t) => t.status === 'inconclusive').length;
  const sharedFailures = report.trials.filter((t) => t.status === 'both-fail').length;
  if (unverified) totals.push(unverified + ' inconclusive');
  if (sharedFailures) totals.push(sharedFailures + ' failed on both sides');
  $('summary').textContent = totals.join(' · ');
  if (recorded) {
    $('title').textContent = 'One preview, two executions';
    $('intro').textContent =
      'The same graph returns the same JSON on both versions. Only LangGraph 1.2.15 reruns the finished preview task. This regression was fixed in 1.2.16.';
    $('intro').hidden = false;
  }
  const choose = h('div', null, 'line runControls');
  const runs = h('select');
  runs.setAttribute('aria-label', 'Recovery run');
  records.forEach((r, i) => runs.add(new Option(runLabel(r), i, false, r === report)));
  runs.onchange = () => chooseReport(records[runs.selectedIndex]);
  choose.append(runs);
  const schedules = h('select');
  schedules.setAttribute('aria-label', 'Crash schedule');
  const focus = fails[0] || report.trials[0];
  report.trials.forEach((t, i) => {
    const attempt = report.repeat > 1 ? 'Attempt ' + t.attempt + ' of ' + report.repeat + ' · ' : '';
    schedules.add(
      new Option(attempt + t.schedule.join(' → ') + ' · ' + t.status, i, false, t === focus),
    );
  });
  schedules.disabled = !focus;
  const target = h('div');
  function draw(t) {
    target.replaceChildren();
    if (!t) {
      target.append(h('p', 'No recoverable schedule.', 'dim'));
      return;
    }
    if (recorded) {
      const prefix = h('div', null, 'prelude');
      prefix.append(
        h('span', 'Preview committed'),
        h('span', 'Waiting for approval'),
        h('span', 'Worker stopped'),
        h('span', 'Same snapshot · ' + t.snapshot.slice(0, 10)),
      );
      target.append(prefix);
    }
    const pairs = h('div', null, 'pair');
    for (const k of ['baseline', 'candidate']) {
      const obs = t[k];
      if (obs) pairs.append(recoveryBranch(k, obs, t));
    }
    if (pairs.childElementCount) target.append(pairs);
    if (t.error) target.append(h('p', t.error.detail || t.error.code, 'finding'));
    if (t.baseline) {
      if (recorded) {
        const outcome = h('div', null, 'observed');
        outcome.append(
          h('div', 'Both returned', 'kicker'),
          h('code', JSON.stringify(t.baseline.result)),
        );
        target.append(outcome);
      }
      const shared = h('details');
      shared.append(
        h('summary', 'Shared pre-crash history'),
        listTrace(t.prefix),
        h('div', 'SQLite snapshot · ' + t.snapshot, 'mono dim'),
      );
      target.append(shared);
      addTrace(
        target,
        'Recovery trace',
        [
          ['Baseline', t.baseline],
          ['Candidate', t.candidate],
        ],
        report.values,
      );
    }
    const attempts =
      Number.isInteger(report.repeat) && report.repeat >= 1 && report.repeat <= 100 ? report.repeat : 1;
    const required = attempts * t.schedule.length;
    const replay =
      (report.checkpoints ? '--checkpoints ' : '') +
      (report.redeliver ? '--redeliver ' : '') +
      (attempts > 1 ? '--repeat ' + attempts + ' ' : '') +
      (required > 64 ? '--budget ' + required + ' ' : '') +
      '--schedule ' +
      t.schedule.join(',');
    const tools = h('div', null, 'row');
    tools.append(button('Copy recovery flags', () => copy(replay)));
    if (recorded) {
      for (const [text, url] of [
        [
          'Replication guide ↗',
          'https://github.com/lukiiiz22/agent-chaos-matrix/blob/main/docs/rollback.md',
        ],
        ['Upstream fix #9315 ↗', 'https://github.com/langchain-ai/langgraph/pull/9315'],
      ]) {
        const a = h('a', text);
        a.href = url;
        a.rel = 'noreferrer';
        tools.append(a);
      }
    } else if (historical) {
      tools.append(button('Inspect the LangGraph rollback', () => chooseReport(historical)));
    }
    if (recorded) target.querySelector('.observed').after(tools);
    else target.append(tools);
  }
  schedules.onchange = () => draw(report.trials[schedules.selectedIndex]);
  choose.append(schedules);
  host.append(choose, target);
  host.append(
    h(
      'p',
      'A recovery trial stops a real Python worker and copies its SQLite backup and simulated write history to both revisions. Each attempt starts a new trial.',
      'hint',
    ),
  );
  draw(focus);
}
function configure(t) {
  $('dialogTitle').textContent = live ? 'Configure experiment' : 'Run on your machine';
  $('help').hidden = live;
  $('config').hidden = !live;
  if (!live && historical && report === historical) {
    const command = 'uv run --locked python scripts/verify_history.py';
    $('help').replaceChildren(
      h(
        'p',
        'From a checkout of Agent Chaos Matrix, run the verified example with uv and Python 3.11 or 3.12. It downloads both historical runtimes into temporary environments.',
      ),
      h('code', command),
      button('Copy verification command', () => copy(command), 'primary'),
      h(
        'p',
        'The check deliberately looks for a duplicate in 1.2.15. Verification succeeds only if it finds that difference in all three attempts.',
      ),
    );
  } else if (!live) {
    const help = $('help');
    const runner =
      'uvx --from git+https://github.com/lukiiiz22/agent-chaos-matrix@v0.1.0 agent-chaos-matrix';
    const command = runner + ' serve';
    help.replaceChildren(
      h(
        'p',
        'Start the workbench with uv and Git. Open the loopback URL printed in your terminal. The demo needs no model key.',
      ),
      h('code', command),
      button('Copy launch command', () => copy(command), 'primary'),
    );
    if (demo && report && report.suite === 'release-check' && selected?.faults?.length) {
      const replay = runner + ' demo ' + flags(selected);
      help.append(
        h('p', 'Reproduce the current selection with its controls.'),
        h('code', replay),
        button('Copy command', () => copy(replay)),
      );
    }
    const a = h('a', 'Connect your agent ↗');
    const source =
      report?.suite === 'field-service' ? 'dispatch' : report?.suite === 'mcp-review' ? 'mcp' : null;
    a.href =
      'https://github.com/lukiiiz22/agent-chaos-matrix/' +
      (source
        ? 'tree/main/examples/' + source
        : recovery(report || {})
          ? 'blob/main/docs/recovery.md'
          : 'blob/main/docs/integration.md');
    if (source) a.textContent = 'Reproduce this example ↗';
    a.rel = 'noreferrer';
    help.append(a);
  } else {
    $('formError').textContent = '';
    $('scope').replaceChildren(new Option('All scenarios', ''));
    catalog.scenarios.forEach((s) => $('scope').add(new Option(pretty(s.id), s.id)));
    $('scope').value = t?.case || '';
    $('depth').value = String(t?.faults?.length || 2);
    $('repeat').value = 1;
    $('reduce').checked = (t?.faults.length || 0) > 3;
    showFaults(t?.faults || []);
  }
  $('setup').showModal();
}
function showFaults(chosen = []) {
  const section = $('options');
  section.replaceChildren();
  const info = catalog.scenarios.find((s) => s.id === $('scope').value);
  $('reductionMode').hidden = !info;
  if (!info) $('reduce').checked = false;
  if (info) {
    section.append(
      h('h3', 'Replay specific faults'),
      h(
        'p',
        'Leave unchecked for a depth search. Select up to three faults for replay or up to 32 for reduction.',
        'fine',
      ),
    );
    for (const f of info.faults) {
      const line = h('label'),
        c = h('input');
      c.type = 'checkbox';
      c.value = f.id;
      c.checked = chosen.includes(f.id);
      c.onchange = validChoices;
      line.append(c, h('span', pretty(f.id) + ' · ' + f.target + ' #' + f.at));
      section.append(line);
    }
  }
  validChoices();
}
function validChoices() {
  const boxes = [...$('options').querySelectorAll('input')];
  const selected = boxes.filter((b) => b.checked);
  const info = catalog.scenarios.find((s) => s.id === $('scope').value);
  const site = (box) => {
    const f = info.faults.find((item) => item.id === box.value);
    return f.target + '#' + f.at;
  };
  boxes.forEach(
    (b) =>
      (b.disabled =
        !b.checked &&
        ((!$('reduce').checked && selected.length >= 3) || selected.some((x) => site(x) === site(b)))),
  );
  $('depth').disabled = Boolean(selected.length);
  $('budget').textContent =
    'Budget · ' +
    catalog.budget +
    ' fault trials, plus clean controls. ' +
    (catalog.paired ? 'Both versions run.' : 'Candidate only.');
}
async function request(path, options) {
  const response = await fetch('/api/' + path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || 'A run is already in progress.');
  return body;
}
const post = (path, body) =>
  request(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
async function poll() {
  clearTimeout(pollTimer);
  try {
    const state = await request('status');
    const running = ['running', 'stopping'].includes(state.stage);
    $('progress').hidden = !running;
    $('new').disabled = running;
    $('cancel').disabled = state.stage === 'stopping';
    if (running) {
      $('phase').textContent =
        state.stage === 'stopping'
          ? 'Stopping workers…'
          : pretty(state.phase) +
            ' · ' +
            state.completed +
            '/' +
            state.total +
            ' trials · ' +
            state.violations +
            ' violations';
      $('meter').max = state.total || 1;
      $('meter').value = state.completed || 0;
      pollTimer = setTimeout(poll, 500);
    } else if (state.stage === 'finished' && !reports.some((r) => r.id === state.id)) {
      const data = await request('history');
      const latest = data.find((r) => r.id === state.id);
      if (!latest) throw new Error('Report saved on disk but not available in this view.');
      reports.unshift(latest);
      chooseReport(latest);
      toast('Experiment complete');
    } else if (state.stage === 'error') toast('Experiment failed · ' + state.error);
    else if (state.stage === 'cancelled') toast('Run cancelled');
  } catch (e) {
    $('progress').hidden = true;
    $('new').disabled = false;
    toast(e.message);
  }
}
$('config').onsubmit = async (e) => {
  e.preventDefault();
  const faults = [...$('options').querySelectorAll('input:checked')].map((c) => c.value);
  try {
    await post('start', {
      scenario: $('scope').value || null,
      depth: Number($('depth').value),
      repeat: Number($('repeat').value),
      faults,
      reduce: $('reduce').checked,
    });
    $('setup').close();
    await poll();
  } catch (err) {
    $('formError').textContent = err.message;
  }
};
$('scope').onchange = () => {
  $('reduce').checked = false;
  showFaults();
};
$('reduce').onchange = () => {
  if (!$('reduce').checked)
    [...$('options').querySelectorAll('input:checked')].slice(3).forEach((b) => (b.checked = false));
  validChoices();
};
$('cancel').onclick = async () => {
  try {
    await post('cancel', {});
    await poll();
  } catch {
    await poll();
  }
};
$('close').onclick = () => $('setup').close();
$('new').textContent = live ? 'New run' : 'Run locally';
$('new').onclick = $('emptyRun').onclick = () => configure(null);
$('history').onclick = () => selectTab('history');
$('shrink').onclick = () => chooseReport(reports.find((r) => r.reduction));
$('mcp').onclick = () => chooseReport(reports.find((r) => r.suite === 'mcp-review'));
$('recovery').onclick = () => chooseReport(reports.find(recovery));
$('workspace').onclick = () => chooseReport(reports.find((r) => !recovery(r)));
$('filter').onchange = paintRows;
['baseline', 'candidate'].forEach(
  (name) =>
    ($(name).onclick = () => {
      side = name;
      chooseTrial(selected);
    }),
);
$('download').onclick = () => {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' }),
  );
  const a = h('a');
  a.href = url;
  a.download = 'agent-chaos-' + (report.id || 'recovery').slice(0, 12) + '.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 500);
};
$('open').onclick = () => $('file').click();
$('file').onchange = async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  const previous = report;
  try {
    if (file.size > 16 * 1024 * 1024) throw Error();
    const entry = JSON.parse(await file.text());
    if (
      !['agent-chaos-matrix/v1', 'agent-chaos-matrix/recovery/v1'].includes(entry.schema) ||
      !Array.isArray(entry.trials) ||
      entry.trials.length > 1200
    )
      throw Error();
    const id = (s) => typeof s === 'string' && /^[a-z0-9_][a-z0-9_./-]{0,95}$/i.test(s);
    if (!recovery(entry)) {
      if (
        !id(entry.suite) ||
        !entry.scenarios.length ||
        entry.scenarios.length > 64 ||
        entry.scenarios.some((s) => !id(s.id) || s.faults.length > 32 || s.faults.some((f) => !id(f.id)))
      )
        throw Error();
      if (entry.trials.some((t) => !id(t.case) || !Array.isArray(t.faults) || !t.faults.every(id)))
        throw Error();
    } else if (
      !Number.isInteger(entry.repeat) ||
      entry.repeat < 1 ||
      entry.repeat > 100 ||
      entry.trials.some(
        (t) =>
          !Array.isArray(t.schedule) ||
          !t.schedule.length ||
          t.schedule.length > 3 ||
          !t.schedule.every((s) => typeof s === 'string' && /^[a-z]+:[A-Za-z0-9_./-]+#[0-9]+$/.test(s)),
      )
    )
      throw Error();
    reports.unshift(entry);
    chooseReport(entry);
  } catch {
    if (reports[0] === report && previous !== report) reports.shift();
    chooseReport(previous);
    selectTab('history');
    toast('Choose an Agent Chaos Matrix JSON report under 16 MiB.');
  } finally {
    $('file').value = '';
  }
};
function start() {
  if (demo) {
    const hash = location.hash.slice(1);
    const linked = {
      rollback: historical,
      recovery: reports.find(recovery),
      reduction: reports.find((r) => r.reduction),
      mcp: reports.find((r) => r.suite === 'mcp-review'),
    };
    if (Object.hasOwn(linked, hash) && linked[hash]) {
      chooseReport(linked[hash]);
      return;
    }
    chooseReport(reports[0]);
    if (report.scenarios.some((s) => s.id === hash)) chooseCase(hash);
  } else chooseReport(reports[0]);
}
start();
if (demo) window.addEventListener('hashchange', start);
if (live) poll();
