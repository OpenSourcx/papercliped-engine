// A job's page: its files, its checks and its links.

// python -m http.server serves an HTML index for directories; read its links.
async function listFiles(dir) {
  const doc = new DOMParser().parseFromString(await fetchText(dir), 'text/html')
  const hrefs = [...doc.querySelectorAll('a')].map((a) => decodeURIComponent(a.getAttribute('href')))
  const out = []
  for (const h of hrefs) {
    if (h === 'runner/') continue // listed but never served: its 404 stopped the whole card
    if (h.endsWith('/')) out.push(...(await listFiles(dir + h)).map((f) => h + f))
    else if (h.endsWith('.md')) out.push(h)
  }
  return out
}

const ORDER = ['issue.md', 'intake.md', 'memory.md', 'spec.md', 'build.md', 'decision.md', 'accept.md', 'rejection.md']
const ROUND_ORDER = ['checks', 'review-code', 'review-security', 'review-ux', 'review-ui', 'merge-checks']

function fileRank(path) {
  if (ORDER.includes(path)) return [0, ORDER.indexOf(path), path]
  const round = path.match(/^round-(\d+)\/(.+)\.md$/)
  if (round) return [2, Number(round[1]) * 10 + ROUND_ORDER.indexOf(round[2]), path]
  return [1, 0, path] // intake-<k>.md, feedback-<k>.md
}

function sortFiles(files) {
  return files.sort((a, b) => {
    const [x, y] = [fileRank(a), fileRank(b)]
    return x[0] - y[0] || x[1] - y[1] || x[2].localeCompare(y[2])
  })
}

function tone(first) {
  if (/^(VERDICT:\s*PASS|GATE:\s*PASS|APPROVE|STATUS:\s*READY|DECISION:\s*ACCEPT)$/.test(first)) return 'good'
  if (/^(VERDICT:\s*CHANGES|DECISION:\s*NEEDS-INFO)$/.test(first)) return 'warn'
  if (/^(ESCALATE|REJECTED|STATUS:\s*BLOCKED|GATE:\s*FAIL|DECISION:\s*REJECT)$/.test(first)) return 'stop'
  return null
}

const firstLines = new Map()

const githubChecks = new Map()
let githubPollTimer = null
let githubPollAbort = null
function githubState(item) {
  const v = item.conclusion || item.status || ''
  const tone = v === 'SUCCESS' ? 'good' : ['FAILURE','TIMED_OUT','ACTION_REQUIRED','ERROR','CANCELLED','STARTUP_FAILURE'].includes(v) ? 'stop' :
    ['IN_PROGRESS','QUEUED','PENDING','REQUESTED','WAITING','EXPECTED'].includes(v) ? 'warn' : ''
  const label = (v || 'Unknown').toLowerCase().replaceAll('_', ' ')
  const seconds = (Date.parse(item.completed) - Date.parse(item.started)) / 1000
  const time = Number.isFinite(seconds) && seconds >= 0 ? ` · ${Math.floor(seconds/60)}m ${Math.floor(seconds%60)}s` : ''
  return `<span class="v ${tone}" aria-hidden="true"></span><span>${esc(item.name)}<br><small>${esc(label + time)}</small></span>`
}
function githubResultRow(item) {
  const detail = githubState(item)
  return item.url ? `<a class="file" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${detail}</a>`
    : `<div class="file">${detail}</div>`
}
function githubCheckRows(job) {
  const data = githubChecks.get(job.key)?.data
  if (!job.pr) return ''
  const label = data?.head ? ` · ${esc(data.head.slice(0,7))}` : ''
  const title = `<div class="group">GitHub checks${label}</div>`
  if (!data || data.error) return title +
    `<div class="note">${esc(data?.error || 'Checking GitHub…')}</div>`
  const workflows = (data.workflows || []).map(run => `
    <div class="ci-workflow">
      ${githubResultRow(run)}<small class="ci-attempt">Attempt ${esc(run.attempt)}</small>
      ${run.jobs.map(j => `<div class="ci-job">${githubResultRow(j)}
        <div class="ci-steps">${j.steps.map(githubResultRow).join('')}</div></div>`).join('')}
      ${run.jobs.length ? '' : '<div class="note">No jobs reported for this attempt yet.</div>'}
    </div>`).join('')
  const checks = (data.checks || []).map(githubResultRow).join('')
  const note = data.actions_note ? `<div class="note">${esc(data.actions_note)}</div>` : ''
  return title + (workflows ? '<div class="note">GitHub Actions</div>' + workflows : '') + note +
    (workflows && checks ? '<div class="group">All PR checks</div>' : '') + checks +
    (!workflows && !checks && !data.actions_note ? '<div class="note">No checks reported yet.</div>' : '')
}
function stopGithubPolling() {
  clearTimeout(githubPollTimer)
  githubPollTimer = null
  githubPollAbort?.abort()
  githubPollAbort = null
}
function githubSnapshot(data, prior) {
  if (!prior || (!data.error && !data.actions_retry)) return data
  const stale = 'Showing the last available details while GitHub refreshes.'
  if (data.error && prior.head) return {...prior, actions_note: stale}
  if (!data.head || prior.head !== data.head || !(prior.workflows || []).length) return data
  if (!data.workflows?.length) return {...data, workflows: prior.workflows, actions_note: stale}
  let kept = false
  const workflows = data.workflows.map(run => {
    if (run.loaded) return run
    const saved = prior.workflows.find(r => r.id === run.id && r.attempt === run.attempt)
    if (!saved?.jobs?.length) return run
    kept = true
    return {...run, jobs:saved.jobs}
  })
  return kept ? {...data, workflows, actions_note: stale} : data
}
function loadGithubChecks(job) {
  if (!job.pr || openJobId !== job.key || document.hidden || githubPollTimer || githubPollAbort) return
  let entry = githubChecks.get(job.key)
  if (!entry || entry.pr !== job.pr) {
    entry = {pr: job.pr, started: Date.now(), data: null, retries: 0, failedSince: null, closed: false}
    if (githubChecks.size >= 40) githubChecks.delete(githubChecks.keys().next().value)
    githubChecks.set(job.key, entry)
  }
  if (entry.closed) return
  const controller = new AbortController()
  githubPollAbort = controller
  const q = new URLSearchParams({project: job.project || '', job: job.id})
  void api('api/github-checks?' + q, undefined, {signal: controller.signal}).catch(() => ({error:'GitHub checks unavailable.'})).then(data => {
    if (githubPollAbort !== controller) return
    githubPollAbort = null
    entry.data = githubSnapshot(data, entry.data)
    const section = $('d-github-checks')
    if (openJobId !== job.key) return
    if (section) section.innerHTML = githubCheckRows(job)
    const now = Date.now()
    const knownClosed = ['MERGED', 'CLOSED'].includes(data.pr_state || entry.data?.pr_state)
    const incomplete = Boolean(data.error || data.actions_retry)
    if (incomplete) {
      entry.failedSince ??= now
      entry.retries += 1
    } else {
      entry.failedSince = null
      entry.retries = 0
    }
    const retrying = incomplete && now - entry.failedSince < 120000
    entry.closed = knownClosed && !retrying && !data.active
    // Once a PR is terminal, continue cheap metadata discovery while an open PR's drawer
    // is visible, so reruns and new commits recover without reopening the drawer.
    const discovering = !data.checks?.length && !data.workflows?.length && now - entry.started < 120000
    const delay = retrying ? Math.min(60000, 19000 * 2 ** Math.min(2, entry.retries - 1)) :
      !incomplete && (data.active || discovering) ? 19000 : 60000
    if (!entry.closed && !document.hidden) githubPollTimer = setTimeout(() => {
      githubPollTimer = null
      const current = jobs.find(j => j.key === openJobId)
      if (current) loadGithubChecks(current)
    }, delay)
  })
}
document.addEventListener('visibilitychange', () => {
  if (document.hidden) stopGithubPolling()
  else {
    const current = jobs.find(j => j.key === openJobId)
    if (current) loadGithubChecks(current)
  }
})

async function refreshDrawer() {
  const job = jobs.find((j) => j.key === openJobId)
  if (!job) return
  const split = byProvider(job)
  $('d-num').textContent = `${job.project ? `${job.project} · ` : ''}${job.id} · ${job.stage}${job.round ? ` · round ${job.round}` : ''} · $${Number(job.cost_usd).toFixed(2)}${split ? ` (${split})` : ''} · ${elapsed(job)}`
  $('d-title').textContent = job.title
  $('d-links').innerHTML = links(job)
  const rounds = []
  for (let n = 1; n <= job.round; n++) rounds.push(roundRow(job, n, await roundVerdicts(job, n)))
  if (openJobId !== job.key) return
  $('d-facts').innerHTML = jobFacts(job, rounds)
  const wt = workerText(job)
  const wline = wt ? `${workerDot(job, 'drawer')}<span><b>${esc(wt.label)}</b>${wt.detail ? ` · ${esc(wt.detail)}` : ''}${
    wt.error ? `<br><span class="err">${esc(wt.error)}</span>` : ''}</span>` : ''
  if ($('d-worker').innerHTML !== wline) $('d-worker').innerHTML = wline
  $('d-worker').hidden = !wline
  $('d-doing').dataset.doing = job.key
  fillDoing(jobs)
  const cl = recoveryRows(job) + checklistRows(job)
  if ($('d-checklist').innerHTML !== cl) $('d-checklist').innerHTML = cl
  renderActs(job)

  const base = `${job.base}jobs/${job.id}/`
  const files = sortFiles(await listFiles(base))
  if (!openPath || !files.includes(openPath)) openPath = files[0] || null

  let text = null
  if (openPath) {
    text = await fetchText(base + openPath)
    firstLines.set(base + openPath, text.split('\n')[0].trim())
  }
  await Promise.all(files.filter((f) => !firstLines.has(base + f)).map(async (f) => {
    firstLines.set(base + f, (await fetchText(base + f)).split('\n')[0].trim())
  }))

  let group = null
  $('d-files').innerHTML = files.map((f) => {
    const g = f.includes('/') ? f.split('/')[0].replace('round-', 'Round ') : 'Job'
    const head = g !== group ? `<div class="group">${esc(g)}</div>` : ''
    group = g
    const round = f.match(/^round-(\d+)\//)
    const name = round
      ? `<span class="rn">R${round[1]} </span>${esc(f.split('/')[1].replace(/^review-|\.md$/g, ''))}`
      : esc(f)
    const t = tone(firstLines.get(base + f) || '')
    return `${head}<button class="file ${f === openPath ? 'on' : ''}" data-file="${esc(f)}">
      <span class="v ${t || ''}"></span>${name}</button>`
  }).join('') || '<div class="empty">No files yet.</div>'

  if (job.pr) {
    $('d-files').insertAdjacentHTML('beforeend', `<section id="d-github-checks" aria-label="GitHub checks">${githubCheckRows(job)}</section>`)
    loadGithubChecks(job)
  }

  if (text !== openText) {
    openText = text
    $('d-doc').innerHTML = text === null ? '<p class="note">Intake hasn’t written anything yet.</p>' : markdown(text)
  }
}

async function openDrawer(id) {
  if (openJobId !== id) {
    stopGithubPolling()
    githubChecks.delete(id)
  }
  openJobId = id
  actsKey = null
  openPath = null
  openText = undefined
  document.body.classList.add('open')
  try {
    await refreshDrawer()
  } catch (err) {
    $('d-doc').innerHTML = `<p class="note">${esc(err.message)}</p>`
  }
}

function closeDrawer() {
  stopGithubPolling()
  if (openJobId) githubChecks.delete(openJobId)
  openJobId = null
  document.body.classList.remove('open')
}

function writeHash() {
  const parts = []
  if (filter) parts.push(`project=${encodeURIComponent(filter)}`)
  if (hashParam('view') === 'history') parts.push('view=history')
  history.replaceState(null, '', parts.length ? `#${parts.join('&')}` : location.pathname + location.search)
}

function setFilter(name) {
  if (name === filter) return
  filter = name
  historyKey = ''
  writeHash()
  lastRender = ''
  render()
}

window.addEventListener('hashchange', () => {
  filter = hashParam('project')
  if (hashParam('job')) hashJobDone = false
  lastRender = ''
  render()
  showGraphLink()
  openFromHash()
})
document.addEventListener('click', (e) => {
  const completion = e.target.closest('#clear-done, #undo-done, [data-history-day], [data-history-month]')
  if (completion) { completionAction(completion); return }
  const historyJob = e.target.closest('[data-history-job]')
  if (historyJob && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
    e.preventDefault()
    return openDrawer(historyJob.dataset.historyJob)
  }
  const dot = e.target.closest('[data-wdot]')
  if (dot && dot.closest('#board')) {
    tipOpen = tipOpen === dot.dataset.wdot ? null : dot.dataset.wdot
    lastRender = ''
    render().then(() => document.querySelector(`#board [data-wdot="${CSS.escape(dot.dataset.wdot)}"]`)?.focus())
    return
  }
  if (tipOpen && !dot) { tipOpen = null; lastRender = ''; render() }
  if (dot) return
  if (e.target.closest('a')) return
  const projEl = e.target.closest('[data-project]')
  if (projEl) { setPicker(false); $('pick-btn').focus(); return setFilter(projEl.dataset.project) }
  if (!e.target.closest('#picker')) setPicker(false)
  if (e.target.closest('#settings')) return
  if (e.target.closest('#d-acts, #d-act-panel')) return
  const cardEl = e.target.closest('[data-job]')
  if (cardEl) return openDrawer(cardEl.dataset.job)
  const fileEl = e.target.closest('[data-file]')
  if (fileEl) {
    openPath = fileEl.dataset.file
    openText = undefined
    $('d-doc').parentElement.scrollTop = 0
    return refreshDrawer()
  }
  if (e.target.closest('[data-close]')) closeDrawer()
})
for (const type of ['pointerdown', 'keydown']) {
  document.addEventListener(type, () => { if (chimeOn) startAudio() }, true)
}

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    if (tipOpen) { tipOpen = null; lastRender = ''; return render() }
    if ($('picker').classList.contains('open')) { setPicker(false); return $('pick-btn').focus() }
    if ($('settings').classList.contains('on')) return closeSettings()
    return closeDrawer()
  }
  if (e.target.closest?.('#settings, #d-act-panel')) return
  if (e.target.closest?.('[data-wdot]')) return // the dot's own Enter or Space opens its tooltip
  const cardEl = e.target.closest?.('[data-job]')
  if (cardEl && !e.target.closest('a, button') && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); openDrawer(cardEl.dataset.job) }
})
