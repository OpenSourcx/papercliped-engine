// Done today, Clear done and History.

let dashboardZone = validZone(Intl.DateTimeFormat().resolvedOptions().timeZone) || 'UTC'
const browserZone = dashboardZone
let monthChoice = '', dayChoice = '', historyKey = '', doneKey = '', undoTimer = null
const PREF_KEY = 'factory.clear-done.v1'
function validZone(value) {
  if (typeof value !== 'string' || !value) return ''
  try { return new Intl.DateTimeFormat('en-US', {timeZone:value}).resolvedOptions().timeZone }
  catch { return '' }
}
const dateFormatters = new Map()
function dayKey(value, zone) {
  if (!dateFormatters.has(zone)) dateFormatters.set(zone, new Intl.DateTimeFormat('en-US', {timeZone:zone, year:'numeric', month:'2-digit', day:'2-digit'}))
  const parts = dateFormatters.get(zone).formatToParts(value)
  return ['year','month','day'].map((name) => parts.find((p) => p.type === name).value).join('-')
}
const TERMINAL_LABELS = new Map([['merged','Merged'],['completed','Completed'],['rejected','Rejected'],['canceled','Canceled'],['cancelled','Canceled']])
function terminalLabel(job) { return TERMINAL_LABELS.get(job.stage) || '' }
function successful(job) { return job.stage === 'merged' || job.stage === 'completed' }
function completionStamp(job) {
  // Factory records job.ended on WAITING as well. Only terminal records count.
  if (!terminalLabel(job)) return null
  const value = job.ended
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value)) return null
  const stamp = Date.parse(value)
  return Number.isFinite(stamp) ? stamp : null
}
function completionRows(jobs, zone) {
  return jobs.flatMap((job) => {
    const time = completionStamp(job)
    return time === null ? [] : [{job, time, day:dayKey(time, zone), id:JSON.stringify([job.key, job.ended])}]
  }).sort((a,b) => b.time-a.time || String(a.job.key).localeCompare(String(b.job.key)))
}
function dayShift(month, delta) {
  const [y,m] = month.split('-').map(Number)
  return new Date(Date.UTC(y,m-1+delta,1)).toISOString().slice(0,7)
}
function daysInMonth(month) {
  const [y,m] = month.split('-').map(Number)
  return new Date(Date.UTC(y,m,0)).getUTCDate()
}
function emptyPrefs() { return {day:'', scopes:{}} }
let memoryPrefs = emptyPrefs()
function readPrefs(today) {
  let value = memoryPrefs
  try { const stored = localStorage.getItem(PREF_KEY); if (stored) value = JSON.parse(stored) } catch {}
  return value?.day === today && value.scopes && typeof value.scopes === 'object'
    ? value : {day:today, scopes:{}}
}
function savePrefs(value) {
  memoryPrefs = value
  try { localStorage.setItem(PREF_KEY, JSON.stringify(value)) } catch {}
}
function scopeKey(project) { return JSON.stringify([project || '', dashboardZone]) }
function visibleDone(rows, today, viewPrefs) {
  const hidden = new Set(Array.isArray(viewPrefs?.ids) ? viewPrefs.ids : [])
  return rows.filter((r) => r.day === today && successful(r.job) && !hidden.has(r.id))
}
function clearDone(viewPrefs, rows, now) {
  const ids = rows.map((r) => r.id)
  return {ids:[...new Set([...(viewPrefs?.ids || []), ...ids])], undo:ids, until:now+12000}
}
function undoDone(viewPrefs, now) {
  if (!(viewPrefs?.until > now) || !Array.isArray(viewPrefs.undo)) return viewPrefs
  const last = new Set(viewPrefs.undo)
  return {ids:viewPrefs.ids.filter((id) => !last.has(id)), undo:[], until:0}
}
function safeHistoryLink(url) {
  try { const parsed = new URL(url); return ['http:','https:'].includes(parsed.protocol) ? parsed.href : '' }
  catch { return '' }
}
function completionRow(row) {
  const job = row.job
  const hash = '#' + new URLSearchParams({...(job.project ? {project:job.project} : {}), job:job.id}).toString().replace(/\+/g,'%20')
  const when = new Intl.DateTimeFormat([], {timeZone:dashboardZone, hour:'numeric', minute:'2-digit', timeZoneName:'short'}).format(row.time)
  return `<li class="history-row"><a class="history-title" data-history-job="${esc(job.key)}" href="${esc(hash)}">${esc(job.title || job.id)}</a>
    <span class="history-meta">${esc(job.project || 'This project')} · ${esc(terminalLabel(job))} · <time datetime="${esc(job.ended)}">${esc(when)}</time></span>
    <span class="history-links">${link(safeHistoryLink(job.issue_url), 'Issue #'+esc(job.issue || '?'))}
    ${job.pr ? link(safeHistoryLink(job.pr_url), 'PR #'+esc(job.pr)) : ''}</span></li>`
}
function completionViewHref(view) {
  const hash = new URLSearchParams({...filter ? {project:filter} : {}, ...(view==='history' ? {view} : {})})
  return '#' + hash.toString().replace(/\+/g,'%20')
}
function calendarButton(day, rows, current, mobile) {
  const n = rows.filter((r) => successful(r.job)).length
  const other = rows.length-n
  const label = `${day}: ${n} successful${other ? ', '+other+' rejected or canceled' : ''}`
  return `<button type="button" class="gear history-day${mobile ? ' m-day' : ''}" data-history-day="${esc(day)}" aria-label="${esc(label)}"
    aria-pressed="${current===day}">${mobile ? esc(label) : `${Number(day.slice(-2))}<small>${rows.length ? esc([n ? `${n} ✓` : '', other ? `${other} other` : ''].filter(Boolean).join(' · ')) : ''}</small>`}</button>`
}
function renderCompletionViews(view, now=Date.now()) {
  const today = dayKey(now,dashboardZone)
  const current = view==='history'
  $('board').hidden = current
  $('done-today').hidden = current
  $('history-view').hidden = !current
  $('board-link').href = completionViewHref('board')
  $('history-link').href = completionViewHref('history')
  $('board-link').setAttribute('aria-current', current ? 'false' : 'page')
  $('history-link').setAttribute('aria-current', current ? 'page' : 'false')
  const sample = visible()
  const rows = completionRows(sample, dashboardZone)
  if (current) {
    const month = monthChoice || today.slice(0,7)
    const day = dayChoice || today
    const filtered = rows.filter((r) => r.day.startsWith(month + '-'))
    const sorted = new Map()
    for (const r of filtered) { if (!sorted.has(r.day)) sorted.set(r.day,[]); sorted.get(r.day).push(r) }
    const headings = '<span aria-hidden="true"></span>'.repeat(new Date(month+'-01T00:00:00Z').getUTCDay())
    const days = Array.from({length:daysInMonth(month)},(_,i) => month+'-'+String(i+1).padStart(2,'0'))
    const caption = new Intl.DateTimeFormat([], {timeZone:'UTC', month:'long', year:'numeric'}).format(new Date(month+'-01T00:00:00Z'))
    const missing = sample.filter((j) => terminalLabel(j) && completionStamp(j)===null).length
    const body = `<div class="history-bar"><h2>History · ${esc(caption)}</h2>
      <button type="button" class="gear" data-history-month="-1" aria-label="Previous month">‹</button>
      <button type="button" class="gear" data-history-month="1" aria-label="Next month">›</button></div>
      <p class="history-note">Dates and times in ${esc(dashboardZone)} · ${esc(filter || 'All projects')}. ✓ means merged or completed.</p>
      <div class="history-calendar" aria-label="Calendar days">${['Sun','Mon','Tue','Wed','Thu','Fri','Sat'].map((d)=>'<span aria-hidden="true">'+d+'</span>').join('')}${headings}${days.map((d)=>calendarButton(d,sorted.get(d)||[],day,false)).join('')}</div>
      <div class="history-day-list" aria-label="Days with finished jobs">${days.filter((d)=>sorted.has(d)||d===day).map((d)=>calendarButton(d,sorted.get(d)||[],day,true)).join('')}</div>
      <h3>${esc(day)}</h3>${sorted.has(day)?`<ul class="history-rows">${sorted.get(day).map(completionRow).join('')}</ul>`:'<p class="history-note">No finished jobs on this date.</p>'}
      ${missing ? `<p class="history-note">${missing} terminal ${missing===1?'job has':'jobs have'} no recorded finish time and cannot be placed on the calendar.</p>` : ''}`
    if (body!==historyKey) { historyKey=body; $('history-view').innerHTML=body }
  } else {
    const prefs = readPrefs(today).scopes[scopeKey(filter)]
    const visibleRows = visibleDone(rows,today,prefs)
    const undo = prefs?.until > now && prefs.undo?.length
    const body = visibleRows.length ? `<ul class="history-rows">${visibleRows.map(completionRow).join('')}</ul>`
      : '<p class="history-note">No successful jobs visible today. Earlier and hidden jobs are in History.</p>'
    const message = undo ? `<span>${undo} completed ${undo===1?'job hidden':'jobs hidden'} from this board.</span>
      <a href="${esc(completionViewHref('history'))}">View History</a><button type="button" id="undo-done" class="gear">Undo</button>` : ''
    $('clear-done').disabled = !visibleRows.length
    const state = JSON.stringify([body,message])
    if (state!==doneKey) {
      doneKey=state
      if ($('done-rows').innerHTML!==body) $('done-rows').innerHTML=body
      $('done-notice').innerHTML=message
    }
  }
}
function completionAction(button) {
  const activeView = hashParam('view')==='history' ? 'history' : 'board'
  const now = Date.now()
  const today = dayKey(now,dashboardZone)
  const focusedDay = button.dataset.historyDay
  const delta = Number(button.dataset.historyMonth || 0)
  if (button.id==='clear-done' || button.id==='undo-done') {
    const value = readPrefs(today)
    const scope = scopeKey(filter)
    const previous = value.scopes[scope]
    if (button.id==='clear-done') {
      const rows = visibleDone(completionRows(visible(),dashboardZone),today,previous)
      if (!rows.length) return
      value.scopes[scope]=clearDone(previous,rows,now)
    } else {
      const restored = undoDone(previous,now)
      if (restored===previous) return
      value.scopes[scope]=restored
    }
    savePrefs(value)
    clearTimeout(undoTimer)
    undoTimer = setTimeout(()=>renderCompletionViews(hashParam('view')==='history'?'history':'board'),12050)
  } else if (focusedDay) { dayChoice = focusedDay }
  else if (delta) {
    monthChoice=dayShift(monthChoice||today.slice(0,7),delta)
    dayChoice=monthChoice+'-01'
  }
  renderCompletionViews(activeView,now)
  if (button.id==='clear-done') $('undo-done')?.focus()
  else if (button.id==='undo-done') $('clear-done').focus()
  else if (focusedDay) document.querySelector(`${button.classList.contains('m-day')?'.history-day-list':'.history-calendar'} [data-history-day="${focusedDay}"]`)?.focus()
  else if (delta) document.querySelector(`[data-history-month="${delta}"]`)?.focus()
}
