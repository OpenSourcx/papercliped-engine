// The board: its columns, its cards and the project picker.

function verdictOf(line) {
  if (line === null) return 'pending'
  const m = line.match(/^(?:VERDICT|GATE):\s*(PASS|CHANGES|FAIL)$/)
  return m ? m[1] : 'invalid'
}

// A round's verdicts come from its files: the gate first, then each routed reviewer.
async function roundVerdicts(job, n) {
  const key = `${job.key}/${n}`
  if (roundCache.has(key)) return roundCache.get(key)
  const dir = `${job.base}jobs/${job.id}/round-${n}/`
  const v = { gate: verdictOf(await fetchFirst(dir + 'checks.md')), reviews: {} }
  if (v.gate === 'PASS') {
    await Promise.all(Object.keys(job.agents?.reviewers || {}).map(async (r) => {
      v.reviews[r] = verdictOf(await fetchFirst(`${dir}review-${r}.md`))
    }))
  }
  const settled = v.gate === 'FAIL' || (v.gate === 'PASS' && Object.values(v.reviews).every((x) => x === 'PASS' || x === 'CHANGES'))
  if (settled && n < job.round) roundCache.set(key, v)
  return v
}

function chip(label, v, waiting, title, extra = '') {
  const cls = ['PASS', 'CHANGES', 'FAIL'].includes(v) ? v : v === 'pending' ? (waiting ? 'wait' : '') : 'bad'
  return `<span class="chip ${extra} ${cls}" title="${esc(title)}: ${esc(v)}">${esc(label)}</span>`
}

function roundRow(job, n, v) {
  const current = n === job.round
  const cells = [chip('gate', v.gate, current && job.stage === 'gate', 'gate', 'gate')]
  if (v.gate === 'PASS') {
    for (const r of Object.keys(job.agents.reviewers)) {
      cells.push(chip(SHORT[r] || r, v.reviews[r], current && job.stage === 'review', r))
    }
  }
  return `<div class="round"><span class="r">R${n}</span>${cells.join('')}</div>`
}

function elapsed(job) {
  const end = job.ended ? new Date(job.ended) : new Date()
  const min = Math.max(0, Math.floor((end - new Date(job.started)) / 60000))
  return min >= 60 ? `${Math.floor(min / 60)}h${String(min % 60).padStart(2, '0')}m` : `${min}m`
}

// The example jobs keep their issue and PR numbers but have no URLs.
const link = (url, text) =>
  url ? `<a href="${esc(url)}" target="_blank" rel="noopener">${text}</a>` : `<span>${text}</span>`

function links(job) {
  const out = [link(job.issue_url, `issue #${job.issue}`)]
  if (job.pr) out.push(link(job.pr_url, `PR #${job.pr}`))
  return out.join('')
}

function byProvider(job) {
  const by = Object.entries(job.cost_by_provider || {}).filter(([, v]) => Number(v) > 0)
  return by.map(([k, v]) => `${k} $${Number(v).toFixed(2)}`).join(' · ')
}

// The exact commit this round's reviews read (factory/lib/factorylib/reviewed.py).
function reviewedAt(job) {
  const r = job.reviewed
  return r?.head && r.round === job.round
    ? `<span title="${esc(`Reviewed commit: ${r.head}`)}">reviewed ${esc(r.head.slice(0, 7))}</span>` : ''
}

// What it is, where it stands and what it waits for. Cost, age, rounds, routing and the
// target branch are in the drawer. The dot is the worker; risk is always the word.
function card(job) {
  const live = active(job)
  const human = job.stage === 'needs-human'
  return `
    <article class="card ${live ? 'live' : ''} ${human ? 'human' : ''} ${job.stage}"
             data-job="${esc(job.key)}" tabindex="0">
      ${showProject() ? `<span class="proj-tag">${esc(job.project)}</span>` : ''}
      <div class="card-top">
        ${workerDot(job)}
        <span class="state">${esc(STAGE_TEXT[job.stage] || job.stage)}</span>
        ${job.intake?.risk === 'high' ? '<span class="risk-high">high risk</span>' : ''}
      </div>
      <p class="feature">${esc(job.title)}</p>
      <p class="doing" data-doing="${esc(job.key)}" hidden></p>
      <div class="links">${links(job)}</div>
      ${checklistLine(job)}
      ${mergeHint(job)}
    </article>`
}

// The rest of a job's facts, in the drawer.
function jobFacts(job, rounds) {
  const risk = job.intake?.risk
  // The branch this job was created against, when it isn't the project's default: a
  // task group with its own target branch (factory/bin/group --target-branch).
  const target = String(job.target_source || '').startsWith('group:') && job.target_branch
  const meta = [
    risk ? `<span class="risk-${esc(risk)}">${esc(risk)} risk</span>` : '',
    target ? `<span title="${esc(`Target branch: ${job.target_branch} (${job.target_source})`)}">→ ${esc(job.target_branch)}</span>` : '',
    reviewedAt(job),
  ].join('')
  return (meta && `<div class="meta">${meta}</div>`) + (rounds.length ? `<div class="rounds">${rounds.join('')}</div>` : '')
}

// What the merge waits on: a maintainer's approval of one exact head, or, once a
// head is approved, GitHub's checks or a fix (never a second approval prompt).
//
// A card never offers what the board can't do. factory/bin/job records on the job
// what stopped it (`blocked`), and that is what the card says -- a conflict, a head
// that moved, a GitHub it couldn't reach -- with the next step, instead of inviting
// a tap that would refuse.
function mergeHint(job) {
  const wait = job.merge_wait, want = job.approval_wanted
  if (job.blocked) {
    return `<div class="hint stop">${esc(job.blocked.why)}. ${esc(job.blocked.next || '')}</div>`
  }
  if (job.repair && LIVE.has(job.stage)) {
    const n = job.repair.files?.length || 0
    return `<div class="hint">Fixing the conflict with ${esc(job.repair.base || 'the target branch')}${
      n ? ` in ${n} file${n === 1 ? '' : 's'}` : ''}: build, gate, review and approve run again on this branch, then the merge you already set up picks up the head it pushes.</div>`
  }
  if (wait) return `<div class="hint">${esc(wait.text.split('\n')[0])}</div>`
  if (job.stage !== 'needs-human') return ''
  const head = approvalHead(job)
  // What GitHub already says beats an invitation to tap: a card never asks for an
  // approval that would be refused.
  const block = prBlock(job)
  if (block) {
    return `<div class="hint ${block.what === 'computing' ? '' : 'stop'}">${
      esc(block.why)}. ${esc(block.next)}</div>`
  }
  if (SESSION?.actions) {
    const can = job.pr && head
    return `<div class="hint">Tap to ${can ? `approve head ${esc(head.slice(0, 7))} of PR #${esc(job.pr)}` : 'answer'}, reject or reply</div>`
  }
  return `<div class="hint">${job.pr && head ? `A maintainer approves head ${esc(head.slice(0, 7))} of PR #${esc(job.pr)} on the board, or with factory/bin/job accept in a terminal<br>` : ''}or give feedback: /factory &lt;anything&gt;</div>`
}

// The exact head an Accept would be bound to: what an install that records the
// approval it wants says, else the head GitHub reported for this PR a moment ago.
// Without one there is nothing to approve, and no Accept is offered.
function approvalHead(job) {
  const want = job.approval_wanted?.head
  if (want) return String(want)
  const data = githubChecks.get(job.key)?.data
  return data && !data.error && data.head ? String(data.head) : null
}

// Why the head an Accept would approve wasn't reviewed, or null. job.approval_wanted
// says it for the head it names; a job from an older Factory has no such answer.
function notReviewed(job, head) {
  const want = job.approval_wanted
  if (want && want.head === head && 'unreviewed' in want) return want.unreviewed
  return job.reviewed?.head === head ? null : 'Factory has no record that this commit was reviewed'
}

// What GitHub already knows about this PR, when the drawer has asked it. Four
// things look alike on a card and are not the same: GitHub still working the
// answer out, a policy hold, a failing check, and a real conflict. Only the last
// one can be repaired, and only it offers the button.
function prBlock(job) {
  const d = githubChecks.get(job.key)?.data
  if (!d || d.error) return null
  if (['MERGED', 'CLOSED'].includes(d.pr_state)) {
    return { what: 'closed', why: `PR #${job.pr} is ${String(d.pr_state).toLowerCase()}, not open`,
             next: 'Nothing here can merge it. Reject the job, or reopen the PR on GitHub.' }
  }
  if (d.mergeable === 'CONFLICTING' || d.merge_state === 'DIRTY') {
    return { what: 'conflict', why: `PR #${job.pr} conflicts with ${d.base || 'its base branch'}`,
             next: 'Fix conflict sends it back through the pipeline to be merged with the target and fixed.' }
  }
  if (d.mergeable === 'UNKNOWN') {
    return { what: 'computing', why: `GitHub is still working out whether PR #${job.pr} can merge`,
             next: 'The buttons come back as soon as it answers; nothing is lost.' }
  }
  if (d.merge_state === 'BLOCKED') {
    return { what: 'policy', why: `GitHub is holding PR #${job.pr} on ${d.base || 'its base'}`,
             next: 'A required review or check is missing on GitHub. It merges once GitHub allows it.' }
  }
  if (['UNSTABLE', 'BEHIND'].includes(d.merge_state)) {
    return { what: 'checks', why: `PR #${job.pr}'s checks are not green`,
             next: 'See the checks below. Reply with what should change, or retry the round.' }
  }
  return null
}

// On the main board with more than one project: tag cards and offer a filter.
const showProject = () => projects !== null && projects.length > 1 && !filter

function visible() {
  return filter ? jobs.filter((j) => j.project === filter) : jobs
}

function money(n) { return `$${n.toFixed(2)}` }

function renderProjects() {
  const picker = $('picker')
  if (projects === null || projects.length < 2) { picker.hidden = true; return }
  if (filter && !projects.some((p) => p.name === filter)) filter = ''
  const counts = (list) => {
    const live = list.filter(active).length
    const human = list.filter((j) => j.stage === 'needs-human').length
    const cost = list.reduce((sum, j) => sum + Number(j.cost_usd || 0), 0)
    return `<span class="n">${list.length}</span>${
      live ? `<span class="live-n" title="running">● ${live}</span>` : ''}${
      human ? `<span class="human-n" title="needs you">! ${human}</span>` : ''}<span class="n">${money(cost)}</span>`
  }
  const item = (name, label, list) => `<button class="pick-item ${filter === name ? 'on' : ''}" role="menuitemradio"
    aria-checked="${filter === name}" data-project="${esc(name)}"><span class="name">${esc(label)}</span>${counts(list)}</button>`
  const menu = item('', 'All projects', jobs) +
    projects.map((p) => item(p.name, p.name, jobs.filter((j) => j.project === p.name))).join('')
  if ($('pick-menu').innerHTML !== menu) $('pick-menu').innerHTML = menu
  const human = jobs.filter((j) => j.stage === 'needs-human' && (!filter || j.project === filter)).length
  const btn = `${esc(filter || 'All projects')}${human ? ` <span class="human-n">! ${human}</span>` : ''} <span class="caret">▾</span>`
  if ($('pick-btn').innerHTML !== btn) $('pick-btn').innerHTML = btn
  picker.hidden = false
}

function setPicker(open) {
  $('picker').classList.toggle('open', open)
  $('pick-btn').setAttribute('aria-expanded', String(open))
}
$('picker').addEventListener('focusout', (e) => {
  if (e.relatedTarget && !$('picker').contains(e.relatedTarget)) setPicker(false)
})
$('pick-btn').addEventListener('click', (e) => {
  e.stopPropagation()
  setPicker(!$('picker').classList.contains('open'))
  if ($('picker').classList.contains('open')) $('pick-menu').querySelector('.on, .pick-item')?.focus()
})
$('pick-menu').addEventListener('keydown', (e) => {
  const items = [...$('pick-menu').querySelectorAll('.pick-item')]
  const i = items.indexOf(document.activeElement)
  if (e.key === 'ArrowDown') { e.preventDefault(); items[(i + 1) % items.length]?.focus() }
  if (e.key === 'ArrowUp') { e.preventDefault(); items[(i - 1 + items.length) % items.length]?.focus() }
})

async function render() {
  const problems = [...loadProblems]
  const lanes = wide.matches ? COLUMNS : GROUPS
  const cards = new Map(lanes.map((c) => [c, []]))
  renderProjects()
  const view = hashParam('view') === 'history' ? 'history' : 'board'
  renderCompletionViews(view)
  for (const job of view === 'board' ? visible() : []) {
    if (terminalLabel(job)) continue
    const where = projects !== null && projects.length > 1 ? `${job.project}: ` : ''
    if (!STAGES.has(job.stage)) { problems.push(`${where}Job ${job.id} has unknown stage "${job.stage}"`); continue }
    cards.get(lanes.find((c) => c.stages.includes(job.stage))).push(card(job))
  }
  $('board').classList.toggle('grouped', !wide.matches)
  // Newest first within a column.
  const html = lanes.map((c) => `
    <section class="col ${c.cls || ''}">
      <div class="col-head">
        <h2>${c.label}</h2><span class="who">${c.who}</span>
        <span class="count">${cards.get(c).length || ''}</span>
      </div>
      <div class="cards">${cards.get(c).reverse().join('') || `<div class="empty">${wide.matches ? '—' : 'Nothing here right now.'}</div>`}</div>
    </section>`).join('')
  const banner = problems.map((p) => `<div class="banner">${esc(p)}</div>`).join('')
  if (html + banner !== lastRender) {
    lastRender = html + banner
    $('board').innerHTML = html
    $('banner').innerHTML = banner
  }
  fillDoing(jobs)
  const shown = visible()
  const running = shown.filter(active).length
  const cost = shown.reduce((sum, j) => sum + Number(j.cost_usd || 0), 0)
  const by = {}
  for (const j of shown) for (const [k, v] of Object.entries(j.cost_by_provider || {})) by[k] = (by[k] || 0) + Number(v)
  const split = Object.entries(by).filter(([, v]) => v > 0).sort((a, b) => b[1] - a[1])
    .map(([k, v]) => `${k} $${v.toFixed(2)}`).join(', ')
  $('sub').textContent = projects === null ? '' : projects.length === 1 ? projects[0].name : ''
  const scope = filter ? `${filter}: ` : projects !== null && projects.length > 1 ? 'all projects: ' : ''
  $('totals').textContent = `${scope}${running} running · $${cost.toFixed(2)} API-equivalent${split ? ` (${split})` : ''}`
}

// A job whose file is damaged gets a line at the top instead of a card, so it can't be missed and
// can't stop the other cards. The board checks every field; without it only broken JSON shows.
function setAside(all, states) {
  const wrong = (j) => states?.[j.key]?.problem || j.damaged
  return { jobs: all.filter((j) => !wrong(j)),
    problems: all.filter(wrong).map((j) => (j.project ? `${j.project}: ` : '') + wrong(j)) }
}

async function poll() {
  const status = $('status')
  try {
    projects = await loadProjects()
    const loaded = await loadJobs()
    RUNNER = projects === null ? null : await loadRunner()
    const { jobs: readable, problems } = setAside(loaded, RUNNER)
    jobs = readable
    loadProblems.push(...problems)
    noteHandoffs(RUNNER)
    await render()
    showGraphLink()
    openFromHash()
    if (openJobId) await refreshDrawer()
    status.className = 'status'
    const where = projects === null ? 'jobs/' : `${projects.length} project${projects.length === 1 ? '' : 's'}`
    const time = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    status.innerHTML = `<span class="dot"></span><span class="where">${esc(where)} · </span>${time}${
      viewer ? `<span class="viewer"> · ${viewer.github ? `@${esc(viewer.github)}` : `${esc(viewer.name || viewer.login)} via Tailscale`}</span>` : ''}`
  } catch (err) {
    status.className = 'status error'
    status.innerHTML = `<span class="dot"></span>${esc(err.message)}`
  }
}

// The Visual graph and the skills page need the board's API, so their links show
// only on a board served by factory/bin/board.
function showGraphLink() {
  const a = $('graph-link')
  a.hidden = projects === null
  a.href = filter ? `graph#project=${encodeURIComponent(filter)}` : 'graph'
  $('skills-link').hidden = projects === null
  $('skills-link').href = filter ? `skills#project=${encodeURIComponent(filter)}` : 'skills'
}

// The graph opens a job here: #project=<name>&job=<id> opens its drawer once.
let hashJobDone = false
function openFromHash() {
  if (hashJobDone) return
  const id = hashParam('job')
  if (!id) { hashJobDone = true; return }
  const job = jobs.find((j) => j.id === id && (!projects || j.project === (hashParam('project') || j.project)))
  if (!job) return
  hashJobDone = true
  openDrawer(job.key)
}

// factory/bin/board serves projects.json: every project on this machine with the
// factory, each with its jobs under <base>jobs/. Without it (python -m http.server
// in a project's factory/ folder) this is that project's own board.
