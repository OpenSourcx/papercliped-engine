// The Project tab: public or private, what stays out of git, and job backups.

const draftVis = () => String(S.draft.repo?.visibility || 'auto').toLowerCase()
function draftPublic() {
  const vis = draftVis()
  if (vis === 'public') return true
  if (vis === 'private') return false
  const d = S.privacy?.detected
  return !d || d === 'PUBLIC' // unknown counts as public: the safe side
}
function visHow() {
  const vis = draftVis()
  if (vis !== 'auto') return `Set to ${vis} here${vis !== S.privacy?.chosen ? ' (not saved yet)' : ''}.`
  const d = S.privacy?.detected
  if (d) return `GitHub says ${d.toLowerCase()} (gh repo view).`
  return S.privacyLive ? 'GitHub didn’t say (gh isn’t signed in, or the repo isn’t on GitHub), so the factory treats it as public: the safe side.'
    : 'Asking GitHub…'
}
const repoDirty = () => JSON.stringify(S.draft.repo || {}) !== JSON.stringify(S.data.config.repo || {})
const optAttrs = (path, kind = 'optstr') => `data-field='${esc(JSON.stringify(path))}' data-kind="${kind}"`

function renderProjectTab() {
  if (!S.data.privacy) return '<p class="s-note">This board is older than the Project tab. Update the factory (factory/bin/update) to get it.</p>'
  const pub = draftPublic()
  const vis = draftVis()
  const info = S.privacy || { rows: [] }
  let html = `<div class="s-group">Repository</div>
    <div class="srow"><div class="lbl">Visibility<small>repo.visibility</small></div><div>
      <select class="sel" ${optAttrs(['repo', 'visibility'], 'string')} data-rerender aria-label="Repository visibility">
        ${[['auto', 'Auto (ask GitHub)'], ['public', 'Public'], ['private', 'Private']].map(([v, l]) =>
          `<option value="${v}" ${v === vis ? 'selected' : ''}>${l}</option>`).join('')}
      </select>
      <span class="badge ${pub ? 'warn' : 'good'}">${pub ? 'public' : 'private'}</span>
      <div class="detail" style="margin-top:6px">How we know: ${esc(visHow())}</div></div></div>
    <div class="srow"><div class="lbl">Keep config.json in git<small>repo.track_config</small></div><div>
      <input type="checkbox" ${optAttrs(['repo', 'track_config'], 'bool')} data-rerender aria-label="Keep config.json in git"
        ${S.draft.repo?.track_config !== false && !pub ? 'checked' : ''} ${pub ? 'disabled' : ''}>
      <span class="detail">${pub ? 'A public repo never keeps config.json in git.' : 'Off: config.json stays on this machine only.'}</span></div></div>
    <div class="s-group">What stays out of git</div>`
  if (repoDirty()) html += '<p class="s-note">Save to check these against your new repository settings.</p>'
  html += `<div class="tablewrap"><table class="ptable"><thead><tr><th>Path</th><th>Want</th><th>Now</th><th>OK</th><th>Why</th></tr></thead><tbody>
    ${info.rows.map((r) => `<tr><td>${esc(r.path)}${r.locked ? '<span class="badge" title="Fixed for this repo: it can’t be changed here">locked</span>' : ''}</td>
      <td>${esc(r.want)}</td><td>${esc(r.state)}</td><td class="${r.ok ? 'yes' : 'no'}">${r.ok ? 'yes' : 'no'}</td>
      <td class="why">${esc(r.why)}</td></tr>`).join('')}
    </tbody></table></div>
    <div class="row"><button class="btn ${info.rows.some((r) => !r.ok) ? 'primary' : ''}" data-privacyapply ${repoDirty() ? 'disabled' : ''}>Keep these out of git</button>
      <span class="detail">${info.rows.every((r) => r.ok) ? 'All set. ' : ''}Adds lines to .gitignore and stops tracking those files (git rm --cached; they stay on disk). Nothing is committed: check git status and commit .gitignore yourself.</span></div>
    <p class="s-note">API keys never go in the repo either way: they live in ~/.factory/secrets.json on this machine.</p>`
  return html + renderBackups(pub)
}

function renderBackups(pub) {
  const b = S.draft.backups || {}
  const on = b.enabled === true
  const to = b.to === 'drive' ? 'rclone' : (b.to || 'composio')
  const st = S.backups
  let html = `<div class="s-group">Job backups</div>
    <p class="s-note">A copy of each finished job’s files (issue, spec, reviews, logs) somewhere outside this machine. Off by default.</p>
    <div class="srow"><div class="lbl">Back up jobs<small>backups.enabled</small></div><div>
      <input type="checkbox" ${optAttrs(['backups', 'enabled'], 'bool')} data-rerender aria-label="Back up jobs" ${on ? 'checked' : ''}>
      <span class="detail">${on ? 'On: jobs are copied when they finish.' : 'Off: nothing is copied.'}</span></div></div>
    <div class="srow ${on ? '' : 'dim'}"><div class="lbl">Where to<small>backups.to</small></div><div>
      <select class="sel" ${optAttrs(['backups', 'to'], 'string')} data-rerender aria-label="Where job backups go">
        <option value="composio" ${to === 'composio' ? 'selected' : ''}>Google Drive (Composio)</option>
        <option value="rclone" ${to === 'rclone' ? 'selected' : ''}>Google Drive (rclone)</option>
        <option value="repo" ${to === 'repo' ? 'selected' : ''} ${pub ? 'disabled' : ''}>This repo, own branch${pub ? ' (not for a public repo)' : ''}</option>
      </select>
      ${to === 'repo' && pub ? '<div class="detail" style="color:var(--human);margin-top:6px">This repo is public, so job files can’t go on a branch of it: anyone could read them. Pick Google Drive.</div>'
        : pub ? '<div class="detail" style="margin-top:6px">“This repo” is off: the repo is public, and job files would be readable by anyone.</div>' : ''}</div></div>`
  html += `<div class="pcard ${on ? '' : 'dim'}">`
  if (to === 'composio') {
    html += composioCard(st?.composio, on, b)
  } else if (to === 'rclone') {
    const r = b.rclone || b.drive || {}
    const remote = r.remote || 'gdrive'
    const remotes = st?.rclone_remotes
    const state = !st ? 'Checking…' : remotes === null ? 'rclone isn’t installed' : remotes.includes(remote) ? 'Connected' : 'Not set up'
    const login = S.logins[`drive:${remote}`]
    html += `<div class="top"><span class="dot ${state === 'Connected' ? 'good' : state === 'Checking…' ? '' : 'stop'}"></span><b>Google Drive through rclone</b><span class="num">${esc(state)}</span></div>
      <div class="detail">rclone’s own Google sign-in, with drive.file access: it sees only the files it makes. The token stays in rclone’s config.</div>
      ${remotes === null ? '<div class="detail" style="margin-top:6px">Install it first: sudo apt install rclone (or rclone.org/install).</div>' : ''}
      <div class="srow"><div class="lbl">Remote name<small>backups.rclone.remote</small></div><div class="row" style="margin:0">
        <input class="inp" ${optAttrs(['backups', 'rclone', 'remote'])} data-rerender placeholder="gdrive" value="${esc(r.remote || '')}">
        <button class="btn ${state === 'Connected' ? '' : 'primary'}" data-driveconnect="${esc(remote)}" ${remotes === null ? 'disabled' : ''}>${state === 'Connected' ? 'Connect again' : 'Connect'}</button></div></div>
      ${login ? loginPanel(login) : ''}
      <div class="srow"><div class="lbl">Folder<small>backups.rclone.folder</small></div><div>
        <input class="inp" ${optAttrs(['backups', 'rclone', 'folder'])} placeholder="factory-backups" value="${esc(r.folder || '')}"></div></div>`
  } else {
    html += `<div class="top"><span class="dot ${pub ? 'stop' : 'good'}"></span><b>This repo, own branch</b><span class="num">${pub ? 'blocked: public repo' : 'private repo'}</span></div>
      <div class="detail">Job files go on their own branch of this repo, never on ${esc(S.draft.base_branch || 'main')}, and the branch is pushed to origin.</div>
      <div class="srow"><div class="lbl">Branch<small>backups.repo.branch</small></div><div>
        <input class="inp" ${optAttrs(['backups', 'repo', 'branch'])} placeholder="factory-jobs" value="${esc(b.repo?.branch || '')}"></div></div>`
  }
  return html + '</div><p class="s-note">Save writes these choices to config.json. Keys and sign-ins stay on this machine.</p>'
}

// Google Drive through the Composio CLI on the board's machine. One card per
// state, each with its next step: CLI missing, signed out, Drive not connected,
// several Drive accounts (you pick), connected. No key field: the CLI keeps the
// sign-ins, and nothing here turns backups on or removes an account.
function composioCard(c, on, b) {
  const w = S.cz
  const state = w?.waiting ? 'waiting' : c ? c.state : 'checking'
  const label = w?.waiting ? (w.kind === 'login' ? 'Waiting for the Composio sign-in' : 'Waiting for Google’s consent')
    : !c ? 'Checking…' : c.message
  const tone = state === 'drive_connected' ? 'good' : state === 'waiting' || state === 'unknown' || state === 'checking' ? 'warn'
    : state === 'drive_choose' || state === 'drive_disconnected' ? 'warn' : 'stop'
  const cmd = (x) => x ? `<div class="detail" style="margin-top:4px"><code>${esc(x)}</code></div>` : ''
  const step = c?.next
  let html = `<div class="top"><span class="dot ${tone}"></span><b>Google Drive through Composio</b><span class="num" data-czstate="${esc(state)}">${esc(label)}</span></div>
    <div class="detail">Uses the Composio CLI on the machine this board runs on${c ? ` (${esc(c.host_label)})` : ''}. The CLI keeps the Composio and Google sign-ins; config.json keeps only which Drive account to use.</div>`
  if (w?.waiting) {
    html += `<div class="detail" style="margin-top:6px">${w.kind === 'login' ? 'Finish signing in to Composio in the new tab.' : 'Finish Google’s consent in the new tab.'} This checks every few seconds.</div>
      ${w.url ? `<div class="detail">No new tab? <a href="${esc(w.url)}" target="_blank" rel="noopener noreferrer">Open it here</a>.</div>` : ''}`
  } else if (!c || state === 'unknown') {
    html += '<div class="detail" style="margin-top:6px">Checking the Composio CLI…</div>'
  } else if (state === 'cli_missing') {
    html += `<div class="detail" style="margin-top:6px">${esc(step.say)}:</div>${cmd(step.command)}
      ${c.note ? `<div class="detail" style="margin-top:4px">${esc(c.note)}</div>` : ''}
      <div class="row"><button class="btn" data-czcheck>Check again</button></div>`
  } else if (state === 'signed_out') {
    html += `<div class="row"><button class="btn primary" data-czlogin>Sign in to Composio</button>
      <span class="detail">Opens Composio’s sign-in in a new tab. Or run <code>composio login</code> in a terminal on this machine.</span></div>`
  } else if (state === 'drive_disconnected') {
    html += `${c.note ? `<div class="detail" style="margin-top:6px">${esc(c.note)}</div>` : ''}
      <div class="row"><button class="btn primary" data-czconnect>Connect Google Drive</button>
      <span class="detail">Opens Google’s consent in a new tab${c.email ? `, for Composio account ${esc(c.email)}` : ''}.</span></div>`
  } else if (state === 'drive_choose') {
    html += `<div class="detail" style="margin-top:6px">${c.note ? esc(c.note) + ' ' : ''}Pick the Google Drive account job backups use. Nothing else changes.</div>
      ${c.accounts.map((a) => `<div class="row"><button class="btn" data-czuse="${esc(a.id)}">Use this one</button>
        <span class="detail"><code>${esc(a.id)}</code>${[a.alias, a.display_name, a.word_id].filter(Boolean).map((x) => ' · ' + esc(x)).join('')}</span></div>`).join('')}`
  } else if (state === 'drive_connected') {
    const a = c.accounts.find((x) => x.id === c.using) || { id: c.using }
    html += `<div class="detail" style="margin-top:6px">Backups use Drive account <code>${esc(a.id)}</code>${[a.alias, a.display_name].filter(Boolean).map((x) => ' · ' + esc(x)).join('')}${c.email ? `, through Composio account ${esc(c.email)}` : ''}.</div>
      ${on ? '' : '<div class="detail">Job backups stay off until you turn them on above.</div>'}`
  } else {
    html += `${c.error ? `<div class="detail" style="color:var(--human);margin-top:6px">${esc(c.error)}</div>` : ''}
      ${step ? `<div class="detail" style="margin-top:4px">${esc(step.say)}</div>` : ''}
      <div class="row"><button class="btn" data-czcheck>Check again</button></div>`
  }
  if (w?.error) html += `<div class="detail" style="color:var(--human);margin-top:6px">${esc(w.error)}</div>`
  if (c?.legacy_key_saved) html += `<div class="detail" style="margin-top:6px">An old pasted Composio key is still saved on this machine. The factory doesn’t use it any more; to forget it, run <code>factory/bin/settings key remove COMPOSIO_API_KEY</code>.</div>`
  return html + `<div class="srow"><div class="lbl">Folder<small>backups.composio.folder</small></div><div>
      <input class="inp" ${optAttrs(['backups', 'composio', 'folder'])} placeholder="factory-backups" value="${esc(b.composio?.folder || '')}"></div></div>`
}

// Sign in to Composio, or connect Google Drive: open the CLI's link in a new
// tab, then check every 4 seconds, for up to 10 minutes, until the state moves on.
let czTimer = null
async function composioStart(kind) {
  const win = window.open('', '_blank') // opened now, so the browser doesn't block it
  try {
    const res = await api(kind === 'login' ? 'api/composio/login' : 'api/composio/connect', { project: S.project })
    const url = kind === 'login' ? res.url : res.redirect_url
    if (!url) { if (win) win.close(); S.cz = null; return loadBackups() } // already signed in
    if (win) { win.opener = null; win.location = url } else window.open(url, '_blank', 'noopener')
    S.cz = { waiting: true, kind, url, pending: res.pending || null, started: Date.now() }
    sMsg(kind === 'login' ? 'Finish signing in to Composio in the new tab.' : 'Finish Google’s consent in the new tab.')
    renderSettings()
    clearTimeout(czTimer)
    czTimer = setTimeout(pollComposio, 4000)
  } catch (err) {
    if (win) win.close()
    S.cz = { error: err.message }
    sMsg(err.message, 'bad')
    loadBackups()
  }
}
async function pollComposio() {
  if (!S.cz?.waiting) return
  const project = S.project
  const goal = S.cz.kind === 'login' ? (st) => st.state !== 'signed_out' : (st) => st.state !== 'drive_disconnected'
  try {
    const q = S.cz.pending ? `&pending=${encodeURIComponent(S.cz.pending)}` : ''
    const st = await api(`api/composio/status?project=${encodeURIComponent(project)}${q}`)
    if (project !== S.project) return
    if (goal(st)) {
      S.cz = null
      if (S.backups) S.backups.composio = st
      if (st.version) S.data.version = st.version
      sMsg(st.state === 'drive_connected' ? 'Google Drive is connected.' : st.message, st.state === 'error' ? 'bad' : 'good')
      if (st.connected_account_id) for (const c of [S.data.config, S.draft]) {
        c.backups = c.backups || {}
        c.backups.composio = { ...(c.backups.composio || {}), connected_account_id: st.connected_account_id }
      }
      loadBackups()
    }
  } catch (err) { S.cz = { error: err.message } }
  if (S.cz?.waiting && Date.now() - S.cz.started > 10 * 60 * 1000) {
    S.cz = { error: 'Still waiting after 10 minutes, so the link has probably expired. Press the button again.' }
  }
  if (S.tab === 'project') renderSettings()
  if (S.cz?.waiting) czTimer = setTimeout(pollComposio, 4000)
}
