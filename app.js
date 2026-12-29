'use strict';

const REPO = 'ronshih0130/study-sessions';
const API = `https://api.github.com/repos/${REPO}/issues?labels=session&state=all&per_page=100`;
const LABELS = {
  done: 'Done', skipped: 'Skipped', missed: 'Not checked', upcoming: 'Upcoming',
  unknown: 'Status unavailable', loading: 'Checking status',
};

// ---------- helpers ----------

// Data only ever reaches the page as text nodes.
function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

function httpsUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' ? url.href : null;
  } catch {
    return null;
  }
}

function today() {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function longDate(iso) {
  return new Date(`${iso}T12:00:00`).toLocaleDateString('en-GB',
    { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
}

const areaName = (area) => String(area).replace('-', ' and ');
const sessionHref = (date) => `session.html?d=${encodeURIComponent(date)}`;

async function getJson(path) {
  const response = await fetch(path, { cache: 'no-cache' });
  if (!response.ok) throw Object.assign(new Error(`HTTP ${response.status}`), { status: response.status });
  return response.json();
}

// ---------- status ----------

// Map of issue number to issue, or null when GitHub cannot be read.
async function fetchIssues() {
  try {
    const issues = new Map();
    for (let page = 1; ; page += 1) {
      // The extra parameter skips GitHub's shared 60-second cache.
      const response = await fetch(`${API}&page=${page}&t=${Date.now()}`,
        { cache: 'no-cache', headers: { Accept: 'application/vnd.github+json' } });
      if (!response.ok) return null;
      const batch = await response.json();
      for (const issue of batch) {
        const labelled = issue.labels.some((label) => label.name === 'session');
        if (labelled && !issue.pull_request) issues.set(issue.number, issue);
      }
      if (batch.length < 100) return issues;
    }
  } catch {
    return null;
  }
}

function statusOf(session, issues) {
  if (issues === undefined) return 'loading';
  const issue = issues && issues.get(session.issue);
  if (!issue) return 'unknown';
  if (issue.state === 'closed') {
    return !issue.state_reason || issue.state_reason === 'completed' ? 'done' : 'skipped';
  }
  return session.date < today() ? 'missed' : 'upcoming';
}

const badge = (status) => el('span', { class: `badge ${status}` }, LABELS[status]);

function showNotice(issues) {
  const notice = document.getElementById('notice');
  notice.hidden = issues !== null;
  notice.textContent = issues === null
    ? 'Status unavailable: GitHub could not be reached or is limiting requests. All sessions and materials still work. Try again in a while.'
    : '';
}

// Draw at once, then again with statuses; refresh when the tab comes back.
function watchStatus(draw) {
  let last = 0;
  let latest = 0;
  const refresh = async () => {
    if (document.visibilityState === 'hidden' || Date.now() - last < 3000) return;
    last = Date.now();
    const ticket = ++latest;
    const issues = await fetchIssues();
    if (ticket !== latest) return;
    showNotice(issues);
    draw(issues);
  };
  draw(undefined);
  refresh();
  window.addEventListener('focus', refresh);
  document.addEventListener('visibilitychange', refresh);
  window.addEventListener('pageshow', refresh);
}

// ---------- home ----------

function progressLine(sessions, issues) {
  if (issues === undefined) return 'Checking progress';
  if (issues === null) return 'Progress unavailable';
  const statuses = sessions.map((s) => statusOf(s, issues)); // newest first
  const done = statuses.filter((s) => s === 'done').length;
  const partial = statuses.includes('unknown');
  let streak = 0;
  for (const status of statuses) {
    if (status === 'upcoming') continue;
    if (status === 'done') { streak += 1; continue; }
    if (status === 'unknown') streak = null;
    break;
  }
  return `${partial ? 'At least ' : ''}${done} ${done === 1 ? 'session' : 'sessions'} done · `
    + (streak === null ? 'streak unavailable' : `current streak ${streak}`);
}

function drawHome(sessions, issues) {
  const content = document.getElementById('content');
  if (!sessions.length) {
    content.replaceChildren(el('section', { class: 'card' },
      el('h2', null, 'No sessions yet'),
      el('p', null, 'The first session will appear here once it is published.')));
    return;
  }
  const now = today();
  const next = [...sessions].reverse()
    .find((s) => s.date >= now && !['done', 'skipped'].includes(statusOf(s, issues)));

  const hero = next
    ? el('section', { class: 'card next', 'aria-labelledby': 'next-title' },
      el('p', { class: 'eyebrow' }, next.date === now ? 'Today' : 'Next session'),
      el('p', { class: 'meta' }, `${longDate(next.date)} · ${next.duration_min} min · ${areaName(next.area)}`),
      el('h2', { id: 'next-title' }, next.title),
      el('p', null, next.hook),
      el('p', { class: 'question' }, next.key_question),
      el('p', { class: 'actions' },
        el('a', { class: 'button', href: sessionHref(next.date) }, 'Open session'),
        badge(statusOf(next, issues))))
    : el('section', { class: 'card' },
      el('h2', null, 'No upcoming session yet'),
      el('p', null, 'The next one will appear here once it is published.'));

  const rest = sessions.filter((s) => s !== next);
  content.replaceChildren(
    hero,
    el('p', { class: 'progress' }, progressLine(sessions, issues)),
    el('section', { 'aria-labelledby': 'history-title' },
      el('h2', { id: 'history-title' }, 'History'),
      rest.length
        ? el('ul', { class: 'history' }, rest.map((s) => el('li', null,
          el('a', { href: sessionHref(s.date) },
            el('span', { class: 'meta' }, longDate(s.date)),
            el('span', { class: 'title' }, s.title)),
          badge(statusOf(s, issues)))))
        : el('p', { class: 'muted' }, 'No other sessions yet.')));
}

async function home() {
  const index = await getJson('sessions/index.json');
  const sessions = [...index.sessions].sort((a, b) => b.date.localeCompare(a.date));
  if (!sessions.length) drawHome(sessions, null);
  else watchStatus((issues) => drawHome(sessions, issues));
}

// ---------- session ----------

function section(title, ...children) {
  return el('section', null, el('h2', null, title), ...children);
}

function reading(r) {
  const url = httpsUrl(r.url);
  return el('li', null,
    url ? el('a', { class: 'title', href: url, rel: 'noopener noreferrer', target: '_blank' }, r.title)
      : el('span', { class: 'title' }, r.title),
    el('span', { class: 'meta' }, `${r.publisher} · ${r.minutes} min`,
      r.paywall ? el('span', { class: 'paywall' }, 'Paywall') : null),
    el('span', null, r.angle),
    url ? el('span', { class: 'print-url' }, url) : null);
}

// Only the repo's own SVG files are shown.
function figure(f) {
  if (!/^assets\/\d{4}-\d{2}-\d{2}\/[a-z0-9-]+\.svg$/.test(f.src)) return null;
  return el('figure', null, el('img', { src: f.src, alt: f.alt }), el('figcaption', null, f.caption));
}

function explainer(e) {
  return el('section', { class: 'explainer' },
    el('p', { class: 'eyebrow' }, 'Start here: our short read'),
    el('h2', null, e.title),
    el('p', { class: 'meta' }, `${e.minutes} min read`),
    e.sections.map((part) => {
      const [first, ...others] = part.paragraphs.map((p) => el('p', null, p));
      return [el('h3', null, part.heading), first, ...(part.figures || []).map(figure), ...others];
    }).flat(),
    el('h3', null, 'Sources'),
    el('ul', { class: 'sources' }, e.sources.map((source) => {
      const url = httpsUrl(source.url);
      return el('li', null,
        url ? el('a', { href: url, rel: 'noopener noreferrer', target: '_blank' }, source.title) : source.title,
        url ? el('span', { class: 'print-url' }, url) : null);
    })));
}

function drawSession(s) {
  const status = el('span', { id: 'status', role: 'status' });
  const done = Number.isInteger(s.issue) && s.issue > 0
    ? el('section', { class: 'card done-box' },
      el('p', { class: 'actions' },
        el('a', { class: 'button', href: `https://github.com/${REPO}/issues/${s.issue}`, rel: 'noopener noreferrer', target: '_blank' }, 'Mark as done'),
        status),
      el('p', { class: 'muted' }, 'Closing the issue on GitHub is what marks it done. Close as not planned to skip. The status can take a minute to update.'))
    : status;

  document.title = `${s.title} - Study sessions`;
  document.getElementById('content').replaceChildren(el('article', null,
    el('p', { class: 'meta' }, `${longDate(s.date)} · ${s.duration_min} min · ${areaName(s.area)}`),
    el('h1', null, s.title),
    el('p', null, s.hook),
    el('p', { class: 'question' }, s.key_question),
    s.explainer ? explainer(s.explainer) : null,
    section('Background', s.background.map((p) => el('p', null, p))),
    section('Key terms', el('dl', null, s.key_terms.map((t) => [el('dt', null, t.term), el('dd', null, t.meaning)]).flat())),
    section(s.explainer ? 'Go deeper (optional)' : 'Readings', el('ul', { class: 'readings' }, s.readings.map(reading))),
    section('Agenda', el('ol', { class: 'agenda' }, s.agenda.map((a) => el('li', null,
      el('h3', null, a.title, el('span', { class: 'minutes' }, `${a.minutes} min`)),
      a.prompts.length ? el('ul', null, a.prompts.map((p) => el('li', null, p))) : null)))),
    section('Lenses', el('dl', null, s.lenses.map((l) => [el('dt', null, l.name), el('dd', null, l.question)]).flat())),
    section('Predictions', el('p', null, s.predictions_prompt)),
    section('Backup topic', el('p', null, el('strong', null, s.backup_topic.title), ` — ${s.backup_topic.one_line}`)),
    done));
}

async function sessionPage() {
  const content = document.getElementById('content');
  const date = new URLSearchParams(location.search).get('d') || '';
  const missing = () => content.replaceChildren(el('h1', null, 'Session not found'),
    el('p', null, 'There is no session for that date.'));
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return missing();
  let session;
  try {
    session = await getJson(`sessions/${date}.json`);
  } catch (error) {
    if (error.status === 404) return missing();
    throw error;
  }
  drawSession(session);
  return watchStatus((issues) => {
    document.getElementById('status').replaceChildren(badge(statusOf(session, issues)));
  });
}

// ---------- start ----------

(document.body.dataset.page === 'session' ? sessionPage() : home()).catch(() => {
  document.getElementById('content').replaceChildren(
    el('p', null, 'The sessions could not be loaded. Check your connection and reload.'));
});
