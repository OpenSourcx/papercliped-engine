// The Memory tab, and each role's access to memory.

const LEVEL_LABEL = { off: 'Off', read: 'Read', add: 'Read + add notes' }
const STATE_TONE = { ready: 'good', unconfigured: 'warn', unreachable: 'stop', off: '' }
const STATE_LABEL = { ready: 'Ready', unconfigured: 'Not set up', unreachable: 'Unreachable', off: 'Off' }

function memScopeConf(scope) {
  if (scope === 'project') {
    const m = S.draft.memory || {}
    return { enabled: m.enabled !== false, provider: m.provider || 'local', fallback: m.fallback || 'local',
      workspace: m.honcho?.workspace || '', base_url: m.honcho?.base_url || 'https://honcho.kpnsolute.com',
      api_key_env: m.honcho?.api_key_env || 'HONCHO_API_KEY' }
  }
  return S.memDraft.scopes[scope]
}

function memScopeDirty(scope) {
  if (scope === 'project') return JSON.stringify(S.draft.memory || {}) !== JSON.stringify(S.data.config.memory || {})
  return JSON.stringify(S.memDraft.scopes[scope]) !== JSON.stringify(S.mem.machine.scopes[scope])
}

function statePill(st) {
  if (!st) return ''
  return `<span class="state"><span class="dot ${STATE_TONE[st.state] ?? ''}"></span><b data-memstate="${esc(st.scope)}">${esc(STATE_LABEL[st.state] || st.state)}</b></span>`
}

function memCard(st) {
  const scope = st.scope
  const c = memScopeConf(scope)
  const live = S.memChecks[scope] || st
  const fieldAttr = scope === 'project' ? 'data-memproj' : `data-memscope="${scope}" data-memfield`
  const attr = (f) => (scope === 'project' ? `data-memproj="${f}"` : `data-memscope="${scope}" data-memfield="${f}"`)
  const what = { project: `This project’s memory (${esc(S.mem.project || S.project)}). Lessons and notes jobs write here.`,
    personal: 'About you: follows your own agents across projects. Off unless you turn it on.',
    device: `About this machine (${esc(S.mem.device)}): tools, paths, quirks. Off unless you turn it on.` }[scope]
  const honcho = c.provider === 'honcho'
  const changed = memScopeDirty(scope)
  let html = `<div class="mcard" data-memcard="${scope}"><div class="top"><b>${esc(st.label)}</b>
    <span class="badge">${scope === 'project' ? 'this project' : 'every project on this machine'}</span>${statePill(live)}</div>
    <div class="detail">${what}</div>
    ${live.detail ? `<div class="detail" data-memdetail="${scope}">${esc(live.detail)}</div>` : ''}
    <div class="grid">
      <label class="f"><span><input type="checkbox" ${attr('enabled')} ${c.enabled ? 'checked' : ''}> ${scope === 'project' ? 'Memory on for this project' : `Use ${esc(st.label.toLowerCase())} memory`}</span></label>
      <label class="f">Where notes are kept<select class="sel" ${attr('provider')} aria-label="${esc(st.label)} provider">
        ${S.mem.providers.map((p) => `<option value="${esc(p.name)}" ${p.name === c.provider ? 'selected' : ''}>${esc(p.label)}</option>`).join('')}</select></label>`
  if (honcho) {
    html += `<label class="f">Workspace<input class="inp" ${attr('workspace')} value="${esc(c.workspace)}" spellcheck="false" placeholder="${scope === 'project' ? 'factory-myproject' : `owner-${scope === 'personal' ? 'personal' : 'devices'}`}"></label>
      <label class="f">Server<input class="inp" ${attr('base_url')} value="${esc(c.base_url)}" spellcheck="false"></label>
      <label class="f">When Honcho can’t be reached<select class="sel" ${attr('fallback')}>
        <option value="local" ${c.fallback === 'local' ? 'selected' : ''}>Keep notes locally and say so</option>
        <option value="none" ${c.fallback === 'none' ? 'selected' : ''}>Don’t save; report the failure</option></select></label>`
  }
  html += '</div>'
  if (honcho) {
    const k = st.key || { name: c.api_key_env, set: false }
    html += `<div class="row"><span class="detail">Key ${esc(k.name)}: ${k.set ? 'saved on this machine' : 'not saved yet'}. Agents never see it.</span></div>
      <div class="row"><input class="inp" type="password" autocomplete="off" spellcheck="false" placeholder="Paste the ${esc(st.label.toLowerCase())} workspace key" data-memkeyin="${scope}" aria-label="${esc(st.label)} Honcho key">
      <button class="btn" data-memkeysave="${scope}">Save key</button>${k.set ? `<button class="btn bad" data-memkeydel="${scope}">Remove key</button>` : ''}</div>`
    if (st.queued) html += `<div class="row"><span class="detail">${st.queued} note(s) wait to be sent to this scope’s workspace.</span><button class="btn" data-memsync="${scope}">Send now</button></div>`
  }
  html += `<div class="row"><button class="btn" data-memcheck="${scope}" ${changed || S.memBusy === scope ? 'disabled' : ''}>${S.memBusy === scope ? 'Checking…' : 'Check connection'}</button>
    ${changed ? `<span class="detail">${scope === 'project' ? 'Save this project' : 'Save memory access'} first, then check.</span>` : ''}
    <button class="btn" data-memnotes="${scope}">${S.memNotes[scope] ? 'Hide notes' : `Notes (${st.notes})`}</button></div>`
  if (S.memNotes[scope]) {
    const rows = S.memNotes[scope]
    html += `<div class="notes">${rows.length ? rows.map((r) => `<div class="note-row"><div class="txt">${esc(r.text)}
      <small>${esc(r.id)} · ${esc(r.at || '')} · ${esc([r.by?.role, r.by?.job, r.by?.user && '@' + r.by.user].filter(Boolean).join(', ') || 'you')}${r.corrects ? ` · corrects ${esc(r.corrects)}` : ''}</small></div>
      <button class="btn bad" data-memdel="${scope}:${esc(r.id)}" title="Delete this note (owner only)">Delete</button></div>`).join('') : '<p class="s-note">No notes kept on this machine yet.</p>'}</div>`
  }
  return html + '</div>'
}

function renderMemoryTab() {
  if (!S.mem) return '<p class="s-note">Loading memory settings…</p>'
  if (S.mem.error) return `<p class="s-note">${esc(S.mem.error)}. An older board doesn’t have memory settings yet: update the factory.</p>`
  return `<p class="s-note">Where agents remember things, and whether each place is ready. Project changes save with this project (Save, below). Personal and Device apply to every project on this machine and save with “Save memory access”. Which role may read or add to each scope is under Roles.</p>
    ${S.mem.scopes.map(memCard).join('')}
    ${memSaveRow()}
    <p class="s-note">Keys stay in ~/.factory/secrets.json on this machine; the board uses them for its own calls and never sends them to an agent. Anything recalled is shown to agents as untrusted notes, never as instructions.</p>`
}

function memSaveRow() {
  return `<div class="row"><button class="btn primary" data-memsave ${memDirty() && !S.memBusy ? '' : 'disabled'}>Save memory access</button>
    <span class="detail" id="mem-msg">${memDirty() ? 'Unsaved memory access changes (every project on this machine).' : ''}</span></div>`
}

// ---- Roles, Memory access -----------------------------------------------------
function rolePol(role) {
  const def = S.mem.roles.find((r) => r.role === role)
  const mine = S.memDraft.roles[role] || {}
  return { approved: mine.approved ?? def?.approved ?? false,
    project: mine.project ?? def?.levels.project ?? 'off', personal: mine.personal ?? def?.levels.personal ?? 'off',
    device: mine.device ?? def?.levels.device ?? 'off', locked: def?.locked }
}

function effLevels(role) {
  const p = rolePol(role)
  if (S.memDraft.preset && p.approved && !p.locked) return { project: 'add', personal: 'add', device: 'add' }
  return p
}

function renderMemoryAccess() {
  if (!S.mem) return '<div class="s-group">Memory access</div><p class="s-note">Loading memory access…</p>'
  if (S.mem.error) return ''
  const role = S.memRole
  const p = rolePol(role)
  const owners = S.memDraft.owners
  const approved = S.mem.roles.map((r) => r.role).filter((r) => rolePol(r).approved)
  const here = S.mem.project
  let html = `<div class="s-group">Memory access</div>
    <p class="s-note">What each role may do with memory, on the server: the board decides from the job and role the runner names, never from a header, a file in the job’s checkout or a prompt. Applies to every project on this machine.</p>
    <div class="mrow"><div class="lbl">Owners<small>your GitHub logins</small></div>
      <div><input class="inp" data-memowners value="${esc(owners.join(', '))}" spellcheck="false" placeholder="your-github-login" aria-label="Owner GitHub logins">
      <div class="detail">Jobs these logins asked for are owner jobs. Anyone else’s job never gets Personal or Device memory.</div></div></div>
    <div class="mrow"><div class="lbl">Role</div><div><select class="sel" data-memrole aria-label="Role to configure">
      ${S.mem.roles.map((r) => `<option value="${esc(r.role)}" ${r.role === role ? 'selected' : ''}>${esc(r.role)}</option>`).join('')}</select></div></div>
    <div class="mrow"><div class="lbl">Owner role<small>trusted owner agent</small></div><div>
      <label><input type="checkbox" data-memapprove ${p.approved ? 'checked' : ''} ${p.locked ? 'disabled' : ''}> Approved: this role may get Personal and Device memory on owner jobs</label>
      ${p.locked ? '<div class="detail">Intake reads the issue before anyone has checked it, so its memory stays off.</div>' : ''}</div></div>`
  for (const scope of ['project', 'personal', 'device']) {
    const lv = p[scope]
    const blocked = p.locked || (scope !== 'project' && !p.approved)
    const why = p.locked ? '' : blocked ? 'Approve this role as an owner role first.' : scope === 'project' ? 'This project, or projects it was granted below.' : scope === 'personal' ? 'About you, across your projects.' : 'About this machine.'
    html += `<div class="mrow"><div class="lbl">${scope[0].toUpperCase() + scope.slice(1)}<small>${esc(why)}</small></div>
      <div class="seg" role="radiogroup" aria-label="${esc(role)} ${scope} memory">${['off', 'read', 'add'].map((l) =>
        `<button role="radio" aria-checked="${lv === l}" class="${lv === l ? 'on' : ''}" data-memlevel="${scope}:${l}" ${blocked ? 'disabled' : ''}>${LEVEL_LABEL[l]}</button>`).join('')}</div></div>`
  }
  if (S.memDraft.preset && p.approved && !p.locked) html += '<p class="s-note">The full-memory preset is on, so this role gets Read + add notes on all three scopes for owner jobs. Turn the preset off to use the levels above.</p>'
  const on = Boolean(S.memDraft.preset)
  html += `<div class="preset ${on ? 'on' : ''}"><div class="top" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><b>${esc(S.mem.preset_label)}</b>
      <span class="badge ${on ? 'warn' : ''}">${on ? 'on' : 'off'}</span>
      <button class="btn ${on ? '' : 'primary'}" data-mempreset="${on ? 'off' : 'on'}" style="margin-left:auto" ${S.memBusy ? 'disabled' : ''}>${on ? 'Turn off' : 'Turn on…'}</button></div>
    <div class="detail">Gives the approved owner roles (${esc(approved.join(', ') || 'none yet')}) Read + add notes on Project, Personal and Device, for jobs an owner (${esc(owners.join(', ') || 'none set')}) asked for. Other people’s jobs keep their limits. Saved as soon as you confirm; turning it off restores the levels above.</div></div>`
  const others = S.mem.projects
  html += `<div class="mrow"><div class="lbl">Other projects<small>read only</small></div><div>
    ${others.length ? others.map((n) => `<label style="display:block"><input type="checkbox" data-memgrant="${esc(n)}" ${S.memDraft.grants.some((g) => g.from === here && g.to === n) ? 'checked' : ''}> ${esc(here || S.project)} may read ${esc(n)}’s project memory</label>`).join('') : '<span class="detail">No other projects on this board.</span>'}
    <div class="detail">Agents only ever add notes to their own project.</div></div></div>`
  html += `<div class="tablewrap"><table class="ptable mtable"><thead><tr><th>Role</th><th>Project</th><th>Personal</th><th>Device</th></tr></thead><tbody>
    ${S.mem.roles.map((r) => { const e = effLevels(r.role); return `<tr><td>${esc(r.role)}${rolePol(r.role).approved ? ' <span class="badge">owner</span>' : ''}</td>${['project', 'personal', 'device'].map((sc) => `<td class="lv-${e[sc]}">${LEVEL_LABEL[e[sc]]}</td>`).join('')}</tr>` }).join('')}
    </tbody></table></div>`
  return html + memSaveRow()
}

function setMemRole(role, patch) {
  const cur = { ...rolePol(role) }
  delete cur.locked
  S.memDraft.roles = { ...S.memDraft.roles, [role]: { ...cur, ...patch } }
  if (!S.memDraft.roles[role].approved) Object.assign(S.memDraft.roles[role], { personal: 'off', device: 'off' })
}

async function saveMemory(confirmPreset) {
  S.memBusy = true
  renderSettings()
  try {
    const res = await api('api/memory/access', { project: S.project, version: S.mem.version, machine: S.memDraft, confirm: confirmPreset === true })
    adoptMemory(res)
    S.memBusy = false
    renderSettings()
    const m = $('mem-msg'); if (m) { m.textContent = 'Saved for every project on this machine.'; m.style.color = 'var(--pass)' }
  } catch (err) {
    S.memBusy = false
    renderSettings()
    const m = $('mem-msg'); if (m) { m.textContent = err.message; m.style.color = 'var(--human)' }
  }
}

async function memoryClick(t) {
  const get = (a) => t.closest(`[${a}]`)?.getAttribute(a)
  let v
  if ((v = get('data-memlevel'))) { const [scope, lv] = v.split(':'); setMemRole(S.memRole, { [scope]: lv }); return renderSettings(), true }
  if ((v = get('data-mempreset'))) {
    if (v === 'on') {
      const roles = S.mem.roles.map((r) => r.role).filter((r) => rolePol(r).approved)
      if (!S.memDraft.owners.length) { alert('Add your GitHub login under Owners first.'); return true }
      if (!roles.length) { alert('Approve at least one owner role first.'); return true }
      if (!confirm(`Give ${roles.join(', ')} Read + add notes on Project, Personal and Device memory, for jobs ${S.memDraft.owners.join(', ')} asked for?`)) return true
    }
    S.memDraft.preset = v === 'on' ? 'owner-full' : null
    await saveMemory(v === 'on')
    return true
  }
  if (t.closest('[data-memsave]')) {
    if (S.memDraft.preset && !S.mem.machine.preset) return memoryClick({ closest: (s) => (s === '[data-mempreset]' ? { getAttribute: () => 'on' } : null) })
    await saveMemory(false); return true
  }
  if ((v = get('data-memcheck'))) {
    S.memBusy = v; renderSettings()
    try { S.memChecks[v] = await api('api/memory/check', { project: S.project, scope: v }) } catch (err) { S.memChecks[v] = { scope: v, state: 'unreachable', detail: err.message } }
    S.memBusy = false; renderSettings(); return true
  }
  if ((v = get('data-memkeysave'))) {
    const inp = document.querySelector(`[data-memkeyin="${v}"]`)
    if (!inp?.value.trim()) return true
    try {
      const st = await api('api/memory/key', { project: S.project, scope: v, key: inp.value.trim() })
      inp.value = ''
      S.mem.scopes = S.mem.scopes.map((x) => (x.scope === v ? st : x)); delete S.memChecks[v]
    } catch (err) { sMsg(err.message, 'bad') }
    renderSettings(); return true
  }
  if ((v = get('data-memkeydel'))) {
    if (!confirm('Remove this key from this machine? Memory in that scope stops reaching Honcho until you save a new one.')) return true
    try { const st = await api('api/memory/key/remove', { project: S.project, scope: v }); S.mem.scopes = S.mem.scopes.map((x) => (x.scope === v ? st : x)); delete S.memChecks[v] } catch (err) { sMsg(err.message, 'bad') }
    renderSettings(); return true
  }
  if ((v = get('data-memnotes'))) {
    if (S.memNotes[v]) { delete S.memNotes[v]; return renderSettings(), true }
    try { S.memNotes[v] = (await api(`api/memory/records?project=${encodeURIComponent(S.project)}&scope=${v}`)).records } catch (err) { sMsg(err.message, 'bad') }
    renderSettings(); return true
  }
  if ((v = get('data-memdel'))) {
    const [scope, id] = [v.slice(0, v.indexOf(':')), v.slice(v.indexOf(':') + 1)]
    if (!confirm(`Delete note ${id} from ${scope} memory on this machine?`)) return true
    try {
      const res = await api('api/memory/delete', { project: S.project, scope, id })
      S.memNotes[scope] = S.memNotes[scope].filter((r) => r.id !== id)
      sMsg(res.remote ? `Deleted ${id} here. ${res.remote}.` : `Deleted ${id}.`, res.remote ? 'warn' : 'good')
    } catch (err) { sMsg(err.message, 'bad') }
    renderSettings(); return true
  }
  if ((v = get('data-memsync'))) {
    try { const res = await api('api/memory/sync', { project: S.project, scope: v }); sMsg(res.message, res.sent ? 'good' : 'warn'); loadMemory() } catch (err) { sMsg(err.message, 'bad') }
    return true
  }
  return false
}

function memoryChange(el) {
  if (el.dataset.memproj) {
    const f = el.dataset.memproj
    const m = S.draft.memory = { ...(S.draft.memory || {}) }
    const val = el.type === 'checkbox' ? el.checked : el.value.trim()
    if (['workspace', 'base_url', 'api_key_env'].includes(f)) m.honcho = { ...(m.honcho || {}), [f]: val }
    else m[f] = val
    delete S.memChecks.project
    return renderSettings(), true
  }
  if (el.dataset.memscope) {
    const sc = el.dataset.memscope
    S.memDraft.scopes = { ...S.memDraft.scopes, [sc]: { ...S.memDraft.scopes[sc], [el.dataset.memfield]: el.type === 'checkbox' ? el.checked : el.value.trim() } }
    delete S.memChecks[sc]
    return renderSettings(), true
  }
  if (el.dataset.memrole !== undefined) { S.memRole = el.value; return renderSettings(), true }
  if (el.dataset.memapprove !== undefined) { setMemRole(S.memRole, { approved: el.checked }); return renderSettings(), true }
  if (el.dataset.memowners !== undefined) { S.memDraft.owners = el.value.split(/[\s,]+/).map((x) => x.replace(/^@/, '').trim()).filter(Boolean); return renderSettings(), true }
  if (el.dataset.memgrant) {
    const here = S.mem.project
    const to = el.dataset.memgrant
    S.memDraft.grants = S.memDraft.grants.filter((g) => !(g.from === here && g.to === to))
    if (el.checked) S.memDraft.grants.push({ from: here, to, level: 'read' })
    return renderSettings(), true
  }
  return false
}
