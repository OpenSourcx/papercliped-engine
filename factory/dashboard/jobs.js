// Which column a job is in, and the dot that shows its worker.

const POLL_MS = 2000
// One column per factory role. An integrated job is on its group's branch, waiting for the
// group's own merge, so it isn't finished. Finished jobs are in Done today and History.
const COLUMNS = [
  { label: 'Intake', who: 'intake · routed', stages: ['intake', 'needs-info'] },
  { label: 'Spec', who: 'spec-writer · routed', stages: ['spec'] },
  { label: 'Build', who: 'builder · gate', stages: ['build', 'gate'] },
  { label: 'Review', who: 'routed reviewers', stages: ['review'] },
  { label: 'Approve', who: 'approver · merge', stages: ['approve', 'merging', 'integrated'] },
  { label: 'Needs you', who: 'you', stages: ['needs-human'], cls: 'human' },
]
// The same jobs where columns don't fit: what needs you, then everything under way.
const GROUPS = [
  { label: 'Needs you', who: '', stages: ['needs-human', 'needs-info'], cls: 'human' },
  { label: 'Active jobs', who: '', stages: COLUMNS.flatMap((c) => c.stages).filter((s) => !['needs-human', 'needs-info'].includes(s)) },
]
const STAGE_TEXT = { intake: 'Intake', 'needs-info': 'Waiting for the author', spec: 'Writing the spec', build: 'Building',
  gate: 'Running checks', review: 'In review', approve: 'Approving', merging: 'Merging', 'needs-human': 'Needs you',
  integrated: 'Integrated, not merged', merged: 'Merged', rejected: 'Rejected' }
const STAGES = new Set(COLUMNS.flatMap((c) => c.stages))
const LIVE = new Set(['intake', 'spec', 'build', 'gate', 'review', 'approve', 'merging'])
let RUNNER = null   // {"<project>/<job>": worker status} from the board's api/runner; null without one
let tipOpen = null  // the job whose status-dot tooltip a tap or click opened

// The worker on a job, as factory/bin/runner sees it: running (a live
// heartbeat), queued, stalled (gone or couldn't start, with why) or idle.
const worker = (job) => RUNNER?.[job.key] || null
// Animate only while a worker is really on the job.
const active = (job) => worker(job)?.active === true

// The job's one health state. factory/bin/runner computes it from the latest
// attempt and the worker's live lease; this page never derives it from the stage,
// and shows nothing rather than guessing when a board can't see workers.
function health(job) {
  const w = worker(job)
  return w && w.health ? w.health : null
}

function workerText(job) {
  const w = worker(job)
  if (!w) return LIVE.has(job.stage) ? { label: 'No worker info', detail: `In ${job.stage}. This board can't see workers.` } : null
  if (!w.health && w.state === 'idle' && !w.label) return null
  return { label: w.health_label || w.label || 'No worker', detail: w.reason || w.detail || '',
           error: w.error || '' }
}

// What each agent on the job is doing, from factory/lib/factorylib/activity.py. Kinds of tools
// and times only; a provider that doesn't say which tool it uses is shown as just that.
const since = (s) => (s < 5 ? 'just now' : s < 60 ? `${s}s ago` : `${Math.floor(s / 60)}m ago`)
const lasted = (s) => (s < 60 ? `${s}s` : `${Math.floor(s / 60)}m`)
function doingText(job) {
  return (active(job) ? worker(job).doing || [] : []).map((d) => {
    const what = d.tool === null
      ? (d.shows === 'nothing' ? `waiting for its answer, ${lasted(d.minutes * 60)}` : d.shows === 'output' ? 'working' : 'thinking')
      : d.ok === null ? `using ${d.tool}, ${lasted(d.seconds)}`
        : `last used ${d.tool}, ${lasted(d.seconds)}${d.ok ? '' : ', failed'}`
    return `${d.role}: ${what}${d.shows === 'nothing' ? '' : ` · active ${since(d.age)}`}`
  }).join('\n')
}
// These change every few seconds, so they are filled in where they stand: drawing the
// cards again would take the keyboard's place on the page away.
function fillDoing(all) {
  for (const el of document.querySelectorAll('[data-doing]')) {
    const job = all.find((j) => j.key === el.dataset.doing), text = job ? doingText(job) : ''
    if (el.textContent !== text) el.textContent = text
    el.hidden = !text
  }
}

function workerDot(job, where = 'card') {
  const w = worker(job), t = workerText(job)
  if (!t) return ''
  const state = health(job) || w?.state || 'idle'
  const label = `${t.label}${t.detail ? `: ${t.detail}` : ''}${t.error ? `. ${t.error}` : ''}`
  const id = `tip-${where}-${job.key.replace(/[^A-Za-z0-9_-]/g, '_')}`
  return `<button type="button" class="wdot ${state} ${tipOpen === job.key && where === 'card' ? 'show' : ''}"
    data-wdot="${esc(job.key)}" aria-label="Status: ${esc(label)}" aria-describedby="${id}"
    aria-expanded="${tipOpen === job.key && where === 'card'}"><span class="tip" role="tooltip" id="${id}"><b>${esc(t.label)}</b>${
    t.detail ? ` · ${esc(t.detail)}` : ''}${t.error ? `<span class="err">${esc(t.error)}</span>` : ''}</span></button>`
}
