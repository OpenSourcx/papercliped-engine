// What this page may do, and answering a job that waits on you.

// The board says whether this page may open settings (only on this machine) and
// answer jobs (this machine, or a phone user allowed by name). A project's own
// board (python -m http.server) has neither.
let SESSION = null
async function loadSession() {
  try {
    const res = await fetch('api/session', { cache: 'no-store' })
    SESSION = res.ok ? await res.json() : null
  } catch { SESSION = null }
  $('gear').hidden = !SESSION?.settings
  $('signin').hidden = !SESSION?.sign_in
  $('signin').textContent = SESSION?.github ? 'Sign out' : 'Sign in with GitHub'
  lastRender = ''
}

async function signInOrOut() {
  if (SESSION?.github) {
    if (!confirm(`Sign @${SESSION.github} out of the board on this device?`)) return
    try { await api('api/signout', {}) } catch (err) { alert(err.message); return }
    location.reload()
  } else location.href = 'signin'
}

async function api(path, body, {signal} = {}) {
  const res = await fetch(path, body === undefined ? { cache: 'no-store', signal } : {
    method: 'POST', cache: 'no-store',
    headers: { 'Content-Type': 'application/json', 'X-Factory-Token': SESSION?.token || '' },
    body: JSON.stringify(body),
  })
  let data = {}
  try { data = await res.json() } catch {}
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`)
  return data
}

// ---- Answering a job that waits on you -------------------------------------
// Accept merges the PR (after a confirm), Reject closes the job, Reply sends your
// words to the agent: the builder's next round, or intake for a question.
let actsKey = null
let actMode = null
let actDone = null // { key, text }: what the last answer did, kept while the card moves

// What the job detail says about a job that stopped: the exact step it stopped at,
// one sanitized line a person can act on, the models its role was configured to try
// and how each ended, and what Retry will or won't do. Every control here is the
// board's existing guarded action; this panel starts nothing by itself.
function recoveryRows(job) {
  const w = worker(job)
  const rec = w?.recovery
  if (!w || !rec) return ''
  const state = health(job)
  if (state === 'running' || state === 'done') return ''
  const bits = []
  if (rec.step) bits.push(`<div class="rc-step">Stopped at: <b>${esc(rec.step)}</b>${
    rec.round ? ` · round ${esc(rec.round)}` : ''}${rec.role ? ` · ${esc(rec.role)}` : ''}</div>`)
  if (w.reason) bits.push(`<div class="rc-why ${state === 'stopped' ? 'bad' : ''}">${esc(w.reason)}</div>`)
  if (rec.models?.length) {
    bits.push(`<ul class="rc-models">${rec.models.map((m) => `
      <li class="${esc(m.state.replace(' ', '-'))}"><code>${esc(m.ref)}</code>
        <span class="s">${esc(m.state)}</span>${m.reason ? `<span class="m">${esc(m.reason)}</span>` : ''}</li>`).join('')}</ul>`)
  }
  const foot = [rec.retry ? rec.why : `Retry isn't available: ${rec.why}`, rec.wait, rec.next]
    .filter(Boolean).join(' · ')
  if (foot) bits.push(`<div class="rc-next">${esc(foot)}</div>`)
  return bits.length ? `<section class="recovery ${esc(state || '')}" aria-label="Job health and recovery">${bits.join('')}</section>` : ''
}

function renderActs(job) {
  const waiting = job.stage === 'needs-human' || job.stage === 'needs-info' || Boolean(job.merge_wait)
  const w = worker(job)
  // The one rule for Retry lives in factory/bin/runner (recovery.retry); older
  // boards without it fall back to what this page used to work out itself.
  const canRetry = !waiting && (w?.recovery ? w.recovery.retry === true
    : (w?.state === 'stalled' || (w?.state === 'queued' && w.detail !== 'starting a worker')))
  const head = approvalHead(job), block = prBlock(job)
  const key = `${job.key}|${job.stage}|${job.pr}|${SESSION?.actions}|${canRetry}|${health(job)}|${
    job.merge_wait?.state}|${head}|${block?.why || ''}|${job.blocked?.why || ''}|${job.repair?.head || ''}`
  if (key === actsKey) return
  actsKey = key
  actMode = null
  const bar = $('d-acts'), panel = $('d-act-panel')
  panel.hidden = true
  panel.innerHTML = ''
  if (actDone?.key === job.key) {
    panel.innerHTML = `<p class="act-msg good">${esc(actDone.text)}</p>`
    panel.hidden = false
  }
  if (canRetry && SESSION?.actions) {
    bar.innerHTML = `<button class="btn" data-act="retry">${
      w.state === 'stalled' || health(job) === 'stopped' ? 'Retry' : 'Start now'}</button>`
    bar.hidden = false
    return
  }
  if (!waiting || !SESSION?.actions) { bar.hidden = true; bar.innerHTML = ''; return }
  // Accept needs a head to bind the decision to, and nothing GitHub already says
  // can't merge. Without those the button isn't drawn: Reject and Reply still are,
  // and the panel says what the blocker is instead of a refusal after the tap.
  const canAccept = job.stage === 'needs-human' && job.pr && head && !job.merge_wait && !block
  // A PR that really conflicts can't be accepted, and saying so and stopping leaves
  // the person with nothing to do. In its place, the one action that helps: send the
  // same job back through the pipeline to merge the target in and fix it.
  // One repair per head: once the builder pushes a new one, a PR that still
  // conflicts can be sent back again.
  const canFix = job.stage === 'needs-human' && job.pr && head && !job.merge_wait
    && block?.what === 'conflict' && job.repair?.head !== head
  const human = job.stage === 'needs-human' || job.stage === 'needs-info'
  const why = job.stage === 'needs-human' && job.pr && !job.merge_wait && !canAccept && !canFix
    ? (block || (head ? null : { why: `Waiting for GitHub to say what PR #${job.pr}'s head is`,
                                 next: 'Accept appears once it does: an approval is for one exact head.' }))
    : null
  bar.innerHTML = `
    ${canAccept ? `<button class="btn good" data-act="accept">Accept</button>` : ''}
    ${canFix ? `<button class="btn primary" data-act="fix">Fix conflict</button>` : ''}
    ${job.merge_wait ? `<button class="btn good" data-act="recheck">Check again</button>` : ''}
    ${human ? `<button class="btn bad" data-act="reject">Reject</button>
    <button class="btn" data-act="reply">${job.stage === 'needs-info' ? 'Answer' : 'Reply'}</button>` : ''}`
  bar.hidden = false
  if (why && !actDone) {
    panel.innerHTML = `<p class="act-msg bad">${esc(why.why)}. ${esc(why.next)}</p>`
    panel.hidden = false
  }
}

function showActPanel(job, mode) {
  const panel = $('d-act-panel')
  for (const b of $('d-acts').querySelectorAll('[data-act]')) b.classList.toggle('on', b.dataset.act === mode && actMode !== mode)
  if (actMode === mode) { actMode = null; panel.hidden = true; return }
  actMode = mode
  if (mode === 'accept') {
    const head = approvalHead(job) || '', guarded = job.approval_wanted?.guarded || []
    const review = job.approval_wanted?.review_by
    panel.innerHTML = `
      <p>Approve head <code>${esc(head.slice(0, 7))}</code> of PR #${esc(job.pr)}? Factory merges exactly this head: it syncs it with the base branch, runs the gate, waits for GitHub's checks, then submits a normal GitHub merge. A new push needs a new approval. Nothing is merged the moment you press this.</p>
      ${notReviewed(job, head) ? `<p class="hint stop"><b>Not reviewed:</b> ${esc(notReviewed(job, head))}. Approving merges it without a review.</p>` : ''}
      ${guarded.length && review ? `<p class="hint stop"><b>Guarded work:</b> ${esc(guarded.join('; '))}. ${esc(review.join(' or ') || 'An approver')} must first approve this exact head in a <a href="${esc(job.pr_url || '')}/files" target="_blank" rel="noopener">GitHub review ↗</a>.</p>` : guarded.length ? `<label class="row"><input type="checkbox" id="act-guarded"> Also approve the guarded step: ${esc(guarded.join('; '))}</label>` : ''}
      <textarea class="inp" id="act-text" placeholder="A note for the record (optional)"></textarea>
      <div class="row"><button class="btn good solid" data-go="accept">Approve ${esc(head.slice(0, 7))}</button>
        <button class="btn" data-go="cancel">Cancel</button><span class="act-msg" id="act-msg"></span></div>`
  } else if (mode === 'fix') {
    const head = approvalHead(job) || '', d = githubChecks.get(job.key)?.data
    panel.innerHTML = `
      <p>PR #${esc(job.pr)} conflicts with <code>${esc(d?.base || 'its base branch')}</code>, so there is nothing to approve yet. Send this same job back to fix it? It goes through build, gate, review and approve again on its own branch at head <code>${esc(head.slice(0, 7))}</code>: it merges <code>${esc(d?.base || 'the target')}</code> in, resolves the conflict, and pushes to this same PR. No second pull request, nothing force-pushed, nothing written to <code>${esc(d?.base || 'the target')}</code>. When it comes back the checks run again on the new head, and the merge you already set up carries on from there -- you won't be asked to press Merge to resume it. Any approval of the old head stops counting, because the code will have changed.</p>
      <div class="act-files" id="act-conflict">Working out what conflicts…</div>
      <textarea class="inp" id="act-text" placeholder="Anything the repair should know (optional)"></textarea>
      <div class="row"><button class="btn primary" data-go="fix">Fix conflict</button>
        <button class="btn" data-go="cancel">Cancel</button><span class="act-msg" id="act-msg"></span></div>`
    showConflictFiles(job, head)
  } else if (mode === 'recheck') {
    panel.innerHTML = `
      <p>${esc(job.merge_wait.text.split('\n')[0])} Check GitHub again and merge head <code>${esc(job.merge_wait.head.slice(0, 7))}</code> if it's ready? Your approval of it still stands.</p>
      <div class="row"><button class="btn good solid" data-go="recheck">Check again</button>
        <button class="btn" data-go="cancel">Cancel</button><span class="act-msg" id="act-msg"></span></div>`
  } else if (mode === 'retry') {
    panel.innerHTML = `
      <p>Start a worker on round ${esc(job.round)} again? It picks up where the job is, with the models and permissions in its settings, which may spend money.</p>
      <div class="row"><button class="btn primary" data-go="retry">Start worker</button>
        <button class="btn" data-go="cancel">Cancel</button><span class="act-msg" id="act-msg"></span></div>`
  } else if (mode === 'reject') {
    panel.innerHTML = `
      <p>Reject this job? ${job.pr ? `PR #${esc(job.pr)} is closed and the` : 'The'} issue stays open without the factory label.</p>
      <textarea class="inp" id="act-text" placeholder="Why (posted on the issue)"></textarea>
      <div class="row"><button class="btn bad solid" data-go="reject">Reject job</button>
        <button class="btn" data-go="cancel">Cancel</button><span class="act-msg" id="act-msg"></span></div>`
  } else {
    const who = job.stage === 'needs-info' ? 'Posted on the issue as your answer; intake reads it again.'
      : 'Goes to the builder as feedback for its next round.'
    panel.innerHTML = `
      <p>${who}</p>
      <textarea class="inp" id="act-text" placeholder="${job.stage === 'needs-info' ? 'Your answer' : 'What should change'}"></textarea>
      <div class="row"><button class="btn primary" data-go="reply">Send</button>
        <button class="btn" data-go="cancel">Cancel</button><span class="act-msg" id="act-msg"></span></div>`
  }
  panel.hidden = false
  $('act-text')?.focus()
}

// What the repair would actually touch, worked out in memory on the job's own
// branch and read-only: the target it would merge in and the files that disagree,
// so the panel can show them before anyone commits to anything. If the factory
// finds no conflict after all, the one reason why takes their place.
async function showConflictFiles(job, head) {
  const at = job.key
  let out
  try {
    out = await api(`api/conflict?project=${encodeURIComponent(job.project || '')}&job=${
      encodeURIComponent(job.id)}&head=${encodeURIComponent(head || '')}`)
  } catch (err) {
    out = { conflict: false, why: err.message }
  }
  const box = $('act-conflict')
  if (!box || openJobId !== at || actMode !== 'fix') return
  if (!out.conflict) {
    box.innerHTML = `<span class="act-msg bad">No repair to run: ${esc(out.why || 'nothing to fix')}.</span>`
    const go = $('d-act-panel').querySelector('[data-go="fix"]')
    if (go) go.disabled = true
    return
  }
  const files = out.files || []
  box.innerHTML = `Merging <code>${esc(out.target)}</code> into head <code>${esc(String(out.head).slice(0, 7))}</code>${
    files.length ? ` conflicts in ${files.length} file${files.length === 1 ? '' : 's'}:` : ' conflicts.'}${
    files.length ? `<ul>${files.map((f) => `<li>${esc(f)}</li>`).join('')}</ul>` : ''}`
}

// One request at a time, whatever the browser does with a double tap or a second
// tab: the panel's buttons are disabled for the round trip, and this flag refuses a
// second call even if a click gets through. The server refuses duplicates too (an
// approved head can't be approved twice), and this is what keeps the person from
// seeing two answers to one decision.
let actBusy = false

async function runAct(job, mode) {
  const msg = $('act-msg')
  const text = $('act-text')?.value || ''
  if (actBusy) return
  if (mode === 'reply' && !text.trim()) { msg.className = 'act-msg bad'; msg.textContent = 'Write something to send first.'; return }
  if (mode === 'accept' && job.approval_wanted?.guarded?.length && !job.approval_wanted.review_by && !$('act-guarded')?.checked) { msg.className = 'act-msg bad'; msg.textContent = 'Tick the guarded step to approve it too, or reply instead.'; return }
  if (mode === 'accept' && !approvalHead(job)) { msg.className = 'act-msg bad'; msg.textContent = `Waiting for GitHub to say what PR #${job.pr}'s head is. Nothing was approved.`; return }
  if (mode === 'fix' && !approvalHead(job)) { msg.className = 'act-msg bad'; msg.textContent = `Waiting for GitHub to say what PR #${job.pr}'s head is. Nothing was sent back.`; return }
  actBusy = true
  for (const b of $('d-act-panel').querySelectorAll('button')) b.disabled = true
  msg.className = 'act-msg'
  msg.textContent = 'Working…'
  try {
    const extra = mode === 'accept' ? { head: approvalHead(job), guarded: $('act-guarded')?.checked === true }
      : mode === 'fix' ? { head: approvalHead(job) } : {}
    // 'fix' is the button; 'fix-conflict' is what the board calls the action.
    const res = await api('api/act', { project: job.project || '', job: job.id,
      action: mode === 'fix' ? 'fix-conflict' : mode, text, confirm: mode === 'accept', ...extra })
    msg.className = 'act-msg good'
    msg.textContent = res.message
    actDone = { key: job.key, text: res.message }
    // Work that only started keeps its panel: the card is what says how it ended,
    // and hiding everything here reads as "done".
    $('d-acts').hidden = true
    if (res.started) actsKey = null
  } catch (err) {
    // The server's own words, including a blocker it found before anything ran.
    msg.className = 'act-msg bad'
    msg.textContent = err.message
    for (const b of $('d-act-panel').querySelectorAll('button')) b.disabled = false
  } finally {
    actBusy = false
  }
}

document.addEventListener('click', (e) => {
  const job = jobs.find((j) => j.key === openJobId)
  if (!job) return
  const a = e.target.closest('[data-act]')
  if (a) return showActPanel(job, a.dataset.act)
  const go = e.target.closest('[data-go]')
  if (!go) return
  if (go.dataset.go === 'cancel') { actMode = null; $('d-act-panel').hidden = true; for (const b of $('d-acts').querySelectorAll('.btn')) b.classList.remove('on'); return }
  runAct(job, go.dataset.go)
})
