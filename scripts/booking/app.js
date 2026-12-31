'use strict';
const $ = (id) => document.getElementById(id);
const { faults, records, checks } = JSON.parse($('evidence').textContent);
const page = 'https://lukiiiz22.github.io/agent-chaos-matrix/booking.html';
const locale = {
  zh: {
    switch: 'English',
    eyebrow: '交互实验   /   现场服务预约',
    q: '哪两个故障会让 Agent 重复预约？',
    intro: '用户只点了一次，系统却生成了两份预约。关掉多余的故障，找出仍然会重复预约的最小组合。',
    observed: '实际写入记录',
    traceTitle: '对照每一步的回执',
    share: '复制当前组合链接',
    copied: '已复制',
    reset: '全部关闭',
    all: '全部开启',
    hint: '看最小组合',
    again: '从头挑战',
    why: '这 128 组结果从哪来？',
    how: '7 个故障各有开、关两种状态。把全部 128 种组合分别交给两个版本的 Python Agent，逐项核对独立的模拟服务记录。原版有 32 组重复预约，修复版为 0。这个结果只适用于本例。',
    source: '查看源码与验证脚本 ↗',
    workbench: '查看 ' + checks + ' 组缩减实验 ↗',
    feedback: '提交试用反馈 ↗',
    notice: '本页回放预先跑出的合成实验，耗时为虚拟时间。无需登录，不上传选择，也不会真的预约。',
    names: [
      '地址服务变慢',
      '旧路由策略',
      '日历服务变慢',
      '用户确认延迟',
      '消息重复投递',
      '通知服务变慢',
      '预约回执丢失',
    ],
    lanes: ['原版', '修复版'],
    n: (n) => '已启用 ' + n + ' / 7 项故障',
    qty: () => '份预约',
    normal: '这组没有重复预约',
    tip: '再加一个故障试试。即使消息投递两次，也可能只写入一次。',
    failed: '已复现，继续减少故障',
    guide: '两个版本都返回了 scheduled。观察预约回执的编号，试着一次只关掉一个故障。',
    success: '找到了，两个条件缺一不可',
    explanation:
      '预约已生效，但回执丢失。旧路由在重试时换了幂等键，服务把它当成新请求。修复版先用原键查询，找到了第一份预约。',
    values: ['+200 ms', 'legacy', '+300 ms', '+240 ms', '×2', '+120 ms', 'timeout'],
  },
  en: {
    switch: '中文',
    eyebrow: 'Interactive experiment   /   Field service',
    q: 'Which two faults cause a double booking?',
    intro:
      'One request, two appointments. Turn off the distractions until you find the smallest combination that still books twice.',
    observed: 'Committed writes',
    traceTitle: 'Compare the event traces',
    share: 'Copy link to this set',
    copied: 'Copied',
    reset: 'Disable all',
    all: 'Enable all',
    hint: 'Reveal the pair',
    again: 'Try again',
    why: 'Where do the 128 results come from?',
    how: 'Each of seven faults can be on or off. We ran all 128 combinations on both Python agents and checked the simulated service ledger. The original booked twice in 32 cases. The fix never did in this fixture.',
    source: 'Code & verification ↗',
    workbench: 'Explore the ' + checks + ' tested sets ↗',
    feedback: 'Share feedback ↗',
    notice:
      'Recorded synthetic trials. Times are virtual. Your choices stay in this tab. No account, tracking or real bookings.',
    names: [
      'Slow directory',
      'Stale route',
      'Slow calendar',
      'Late approval',
      'Duplicate message',
      'Slow notification',
      'Lost receipt',
    ],
    lanes: ['Original', 'Fixed'],
    n: (n) => n + ' of 7 faults enabled',
    qty: (n) => (n === 1 ? 'booking' : 'bookings'),
    normal: 'No duplicate in this set',
    tip: 'Try adding a fault. Even two deliveries can produce a single write.',
    failed: 'Reproduced. Can you remove more?',
    guide:
      'Both versions returned scheduled. Watch the receipt numbers as you disable one fault at a time.',
    success: 'You found the pair',
    explanation:
      'The booking committed but the receipt never arrived. The old policy changed the retry key, creating another booking. The fix used the original key to look up the existing receipt.',
    values: ['+200 ms', 'legacy', '+300 ms', '+240 ms', '×2', '+120 ms', 'timeout'],
  },
};
const make = (tag, text, cls) => {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (cls) el.className = cls;
  return el;
};
const booked = (r) =>
  r.events.filter(([op, outcome]) => op === 'book' && outcome.startsWith('committed'));
const duplicates = (m) => booked(records[m][0]).length > 1;
const bits = (m) => faults.map((_, i) => i).filter((i) => m & (1 << i));
const pair = records.findIndex((_, i) => bits(i).length === 2 && duplicates(i));
let mask = 127,
  lang = 'zh';
function update() {
  const t = locale[lang];
  document.documentElement.lang = lang === 'zh' ? 'zh-CN' : 'en';
  document.title = t.q + ' · Agent Chaos Matrix';
  Object.keys(t).forEach((k) => {
    if ($(k) && typeof t[k] === 'string') $(k).textContent = t[k];
  });
  $('select').textContent = t.n(bits(mask).length);
  $('reset').textContent = mask === 0 ? t.all : t.reset;
  $('hint').textContent = mask === pair ? t.again : t.hint;
  $('set').textContent = 'SET ' + String(mask + 1).padStart(3, '0') + ' / 128';
  [...$('choices').children].forEach((b, i) => {
    b.setAttribute('aria-pressed', Boolean(mask & (1 << i)));
    b.replaceChildren(
      make('span', String(i + 1).padStart(2, '0'), 'num'),
      make('span', t.names[i], 'name'),
      make('span', t.values[i], 'value'),
      make('span', '✓', 'tick'),
    );
    b.setAttribute('aria-label', t.names[i] + ' ' + t.values[i]);
  });
  $('lanes').replaceChildren();
  $('traces').replaceChildren();
  records[mask].forEach((r, index) => {
    const writes = booked(r),
      n = writes.length;
    const box = make('div', null, 'lane' + (n > 1 ? ' danger' : ''));
    const count = make('div', null, 'count');
    count.append(make('b', n), make('span', t.qty(n)));
    const receipts = make('div', null, 'receipts');
    writes.forEach((event) => receipts.append(make('span', 'book #' + event[2])));
    box.append(
      make('h3', t.lanes[index]),
      count,
      receipts,
      make('div', r.result + ' · ' + r.events.at(-1)[3] + ' ms', 'meta'),
    );
    $('lanes').append(box);
    const trace = make('div');
    trace.append(make('h3', t.lanes[index]));
    for (const [op, state, receipt, elapsed] of r.events) {
      const entry = make('div', null, 'event');
      entry.append(
        make('strong', op + (receipt ? ' #' + receipt : '')),
        make('span', state + ' · ' + elapsed + ' ms'),
      );
      trace.append(entry);
    }
    $('traces').append(trace);
  });
  const result =
    mask === pair
      ? [t.success, t.explanation]
      : duplicates(mask)
        ? [t.failed, t.guide]
        : [t.normal, t.tip];
  $('conclusion').replaceChildren(make('b', result[0]), make('p', result[1]));
}
function restore() {
  const [, code, state] = location.hash.match(/^#(zh|en)(?:-([0-9]{1,3}))?$/) || [];
  lang = code || 'zh';
  mask = Number(state) <= 127 ? Number(state) : 127;
  update();
}
faults.forEach((_, i) => {
  const b = make('button', null, 'choice');
  b.onclick = () => {
    mask ^= 1 << i;
    update();
  };
  $('choices').append(b);
});
$('reset').onclick = () => {
  mask = mask ? 0 : 127;
  update();
};
$('hint').onclick = () => {
  mask = mask === pair ? 127 : pair;
  update();
};
$('switch').onclick = () => {
  lang = lang === 'zh' ? 'en' : 'zh';
  update();
};
$('share').onclick = async () => {
  const link = page + '#' + lang + '-' + mask;
  try {
    await navigator.clipboard.writeText(link);
    $('share').textContent = locale[lang].copied;
    setTimeout(() => ($('share').textContent = locale[lang].share), 1800);
  } catch {
    window.prompt(locale[lang].share, link);
  }
};
window.addEventListener('hashchange', restore);
restore();
