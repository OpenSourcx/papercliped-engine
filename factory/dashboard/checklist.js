// The spec-to-build checklist.
//
// factory/bin/progress derives the steps from the job's spec and the build marks
// them. This page only reads them. A step is only as true as what the builder
// marked: "pending" means nothing claimed it, never "probably done".
//
// Who kept the states matters as much as the states. `authority` is "coordinator"
// when the runner that started the worker recorded them, and "plan-only" or
// "mirror" when nothing was keeping them -- then the page says so rather than show
// a plan as if it were progress. A step whose evidence the coordinator could not
// see for itself is never drawn as verified: the command that claimed it records
// the step as still in progress, and the claim shows as a note.

const STEP_MARK = { pending: '·', active: '▶', verified: '✓', blocked: '✗' }
const STEP_WORD = { pending: 'not started', active: 'in progress', verified: 'verified', blocked: 'blocked' }
const STALE_AFTER_S = 90   // matches config.json runner.stale_after_seconds's default

function ago(iso) {
  if (!iso) return null
  const s = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000))
  if (!Number.isFinite(s)) return null
  if (s < 60) return `${s}s`
  if (s < 3600) return `${Math.floor(s / 60)}m`
  return `${Math.floor(s / 3600)}h${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}m`
}

function secondsSince(iso) {
  if (!iso) return null
  const s = Math.round((Date.now() - new Date(iso).getTime()) / 1000)
  return Number.isFinite(s) ? Math.max(0, s) : null
}

// An "in progress" step is only in progress while the worker that started it is
// still on the job. A worker that went away, or one that took over from another,
// leaves a step that says so instead of a spinner that lies.
function checklist(job) {
  const data = job?.checklist
  if (!data || !Array.isArray(data.steps)) return null
  const w = worker(job)
  const live = w?.state === 'running'
  const claim = w?.claim_id || null
  const steps = data.steps.map((s) => {
    const age = secondsSince(s.updated_at)
    let stale = null
    if (s.state === 'active' && w) {
      if (!live) stale = 'no worker is on this job'
      else if (s.run && claim && s.run !== claim) stale = 'another worker took the job over; this step is from the earlier run'
      else if (age !== null && age > STALE_AFTER_S) stale = `no update for ${age}s`
    }
    return { ...s, age, ago: ago(s.updated_at), stale }
  })
  const count = (state) => steps.filter((s) => s.state === state).length
  const active = steps.filter((s) => s.state === 'active')
  return {
    ...data, steps,
    counts: { total: steps.length, verified: count('verified'), blocked: count('blocked'),
              active: active.length, pending: count('pending'), stale: steps.filter((s) => s.stale).length },
    current: active.length ? active[active.length - 1] : null,
  }
}

// One line on the card: what is being worked on now, how long ago it moved, and
// how much of the spec the build says it has verified.
function checklistLine(job) {
  const c = checklist(job)
  if (!c || !c.counts.total) return ''
  // Past the build with nothing marked, the builder kept no checklist: "no step started" would be untrue.
  if (job.stage !== 'build' && !c.counts.verified && !c.counts.blocked) return ''
  const done = `${c.counts.verified}/${c.counts.total}`
  const blocked = c.steps.find((s) => s.state === 'blocked')
  const cur = c.current
  let state = 'idle', mark = STEP_MARK.pending, text = 'no step started', when = ''
  if (cur) {
    state = cur.stale ? 'stale' : 'active'
    mark = STEP_MARK.active
    text = cur.text
    when = cur.ago ? ` · ${cur.ago}` : ''
  } else if (blocked) {
    state = 'blocked'; mark = STEP_MARK.blocked; text = blocked.text
    when = blocked.ago ? ` · ${blocked.ago}` : ''
  } else if (c.counts.verified === c.counts.total) {
    state = 'done'; mark = STEP_MARK.verified; text = 'every step verified'
  }
  const label = cur ? `${cur.stale ? 'Stale step' : 'Current step'}: ${text}. ${done} verified`
    : `${done} steps verified`
  return `<div class="steps ${state}" title="${esc(label)}" aria-label="${esc(label)}">
    <span class="mk" aria-hidden="true">${mark}</span><span class="st">${esc(text)}</span><span class="n">${done}${esc(when)}</span></div>`
}

function checklistRows(job) {
  const c = checklist(job)
  if (!c) return '<p class="note">No checklist yet. It is derived from the spec when the job enters build.</p>'
  if (!c.counts.total) {
    return `<p class="note">The spec has no acceptance criteria to derive steps from (${esc(c.source || 'none')}).</p>`
  }
  const kept = c.authority === 'coordinator'
  const head = `<div class="cl-head">Round ${esc(c.round)} · spec ${esc(String(c.spec_revision || '').slice(0, 8))} ·
    ${c.counts.verified} of ${c.counts.total} verified${c.counts.blocked ? ` · ${c.counts.blocked} blocked` : ''}${
    c.counts.stale ? ` · ${c.counts.stale} stale` : ''}${kept ? '' : ' · not being recorded'}</div>`
  const unkept = kept ? '' : `<div class="cl-note">These steps are the spec's plan. No runner is
    recording this job's progress, so nothing here is being marked: a worker reports a step only to
    the runner that started it, and a person can set one from a terminal on this machine.</div>`
  const rows = c.steps.map((s) => `
    <li class="cl ${s.state}${s.stale ? ' stale' : ''}">
      <span class="v" aria-hidden="true">${STEP_MARK[s.state] || '·'}</span>
      <span class="t">${esc(s.text)}
        <span class="sr">: ${esc(STEP_WORD[s.state] || s.state)}</span>
        <span class="m">${esc(s.id)}${s.ago ? ` · ${esc(s.ago)} ago` : ''}${s.attempt > 1 ? ` · attempt ${s.attempt}` : ''}${
        s.evidence ? ` · evidence: ${esc(s.evidence)}` : ''}${s.note ? ` · ${esc(s.note)}` : ''}</span>
        ${s.stale ? `<span class="err">${esc(s.stale)}</span>` : ''}
        ${s.evidence && !s.evidence_seen && s.source === 'coordinator'
          ? '<span class="err">claimed done; the runner could not check that evidence</span>' : ''}</span>
    </li>`).join('')
  const planned = (c.planned_changes || []).length ? `<div class="cl-note">Planned changes in this round: ${
    c.planned_changes.map((p) => `${esc(p.kind)} ${esc(p.text)}`).join('; ')}</div>` : ''
  const rounds = (c.rounds || []).length ? `<div class="cl-note">Earlier rounds: ${
    c.rounds.map((r) => `round ${esc(r.round)} — ${r.verified} verified, ${r.blocked} blocked`).join('; ')}</div>` : ''
  return `${head}${unkept}<ul class="cl-list">${rows}</ul>${planned}${rounds}`
}

async function loadRunner() {
  try {
    const res = await fetch('api/runner', { cache: 'no-store' })
    if (!res.ok) return null
    return (await res.json()).jobs || null
  } catch { return null }
}
const SHORT = { code: 'code', ux: 'ux', ui: 'ui', security: 'sec' }

const $ = (id) => document.getElementById(id)
const esc = (s) => String(s).replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c])

let jobs = []        // every job; on the main board each has its project
let projects = null  // null: a project's own board (served from its factory/ folder)
let loadProblems = []
const hashParam = (k) => decodeURIComponent((location.hash.match(new RegExp(`${k}=([^&]+)`)) || [])[1] || '')
let filter = hashParam('project')
let viewer = null                     // the Tailscale user, on the phone view
const wide = matchMedia('(min-width: 1240px)')
let lastRender = ''
const roundCache = new Map() // "<job>/<n>" -> verdicts of a finished round
let openJobId = null
let openPath = null
let openText = null

async function fetchText(url) {
  const res = await fetch(url, { cache: 'no-store' })
  if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`)
  return res.text()
}

async function fetchFirst(url) {
  try { return (await fetchText(url)).split('\n')[0].trim() } catch { return null }
}
