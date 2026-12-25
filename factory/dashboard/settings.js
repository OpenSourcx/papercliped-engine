// The settings window: its tabs, models, providers and saving.

// One project's config.json at a time. Roles and Providers have their own tabs;
// every other key is on Adaptive, Memory or General, and all of it is in JSON.
const TABS = [
  ['project', 'Project'], ['roles', 'Roles'], ['providers', 'Providers'], ['output', 'Output'],
  ['adaptive', 'Adaptive'], ['memory', 'Memory'], ['machine', 'Machine'], ['general', 'General'], ['json', 'JSON'],
]
const OWN_TABS = new Set(['roles', 'routing', 'surface_reviewers', 'providers', 'adaptive', 'memory', 'repo', 'output', 'backups'])
const S = { project: null, data: null, draft: null, tab: 'project', providers: null, logins: {}, saving: false,
  privacy: null, privacyLive: false, backups: null, machine: null, cz: null, tn: null, tnBusy: false,
  detect: null, detecting: false, ollamaUrl: '', or: null, orBusy: false,
  mem: null, memDraft: null, memRole: 'builder', memChecks: {}, memNotes: {}, memBusy: false, memKeys: {} }
const clone = (x) => JSON.parse(JSON.stringify(x))
const dirty = () => S.data && JSON.stringify(S.draft) !== JSON.stringify(S.data.config)
const memDirty = () => Boolean(S.mem?.machine && S.memDraft) && JSON.stringify(S.memDraft) !== JSON.stringify(S.mem.machine)

function getAt(obj, path) { return path.reduce((o, k) => (o == null ? undefined : o[k]), obj) }
function setAt(obj, path, value) {
  let o = obj
  for (const k of path.slice(0, -1)) { if (typeof o[k] !== 'object' || o[k] === null) o[k] = {}; o = o[k] }
  o[path[path.length - 1]] = value
}
const chainOf = (v) => (Array.isArray(v) ? v : typeof v === 'string' ? [v] : [])
const normRef = (r) => (r === 'current' || r.includes(':') ? r : `claude:${r}`)

function sMsg(text, tone = '') { $('s-msg').className = `msg ${tone}`; $('s-msg').textContent = text }
function sFoot() {
  $('s-save').disabled = !dirty() || S.saving
  $('s-revert').disabled = !dirty() || S.saving
  if (dirty() && !$('s-msg').textContent) sMsg('Unsaved changes')
}

function projectNames() {
  return projects === null ? [] : projects.map((p) => p.name)
}

async function openSettings(tab) {
  if (!SESSION?.settings) return
  const names = projectNames()
  if (!names.length) return
  S.project = S.project && names.includes(S.project) ? S.project : (filter && names.includes(filter) ? filter : names[0])
  S.tab = tab || S.tab
  $('s-project').innerHTML = names.map((n) => `<option ${n === S.project ? 'selected' : ''}>${esc(n)}</option>`).join('')
  $('settings').classList.add('on')
  document.body.style.overflow = 'hidden'
  await loadSettings()
}

function closeSettings() {
  if (dirty() && !confirm(`Close without saving your changes to ${S.project}?`)) return
  if (memDirty() && !confirm('Close without saving your memory access changes?')) return
  $('settings').classList.remove('on')
  document.body.style.overflow = ''
}

async function loadSettings() {
  sMsg('Loading…')
  try {
    S.data = await api(`api/settings?project=${encodeURIComponent(S.project)}`)
    S.draft = clone(S.data.config)
    $('s-file').textContent = S.data.file
    sMsg(S.data.errors.length ? S.data.errors.join(' · ') : '', S.data.errors.length ? 'bad' : '')
  } catch (err) { S.data = null; sMsg(err.message, 'bad') }
  S.providers = null
  S.privacy = S.data?.privacy || null
  S.privacyLive = false
  S.machine = S.data?.machine || null
  S.backups = null
  S.detect = null
  S.or = null
  if (S.data && !S.data.privacy && ['project', 'output', 'machine'].includes(S.tab)) S.tab = 'roles' // an older board
  renderSettings()
  loadProviders(false).then(() => loadProviders(true))
  if (S.data?.privacy) { loadPrivacy(); loadBackups() }
  if (S.data?.machine?.plugin) loadTailnet()
  if (S.data) { loadDetect(); loadOpenRouter(false); loadMemory() }
}

// Memory scopes and per-role access: ~/.factory/memory.json, this machine's owner only.
async function loadMemory() {
  const project = S.project
  try {
    const res = await api(`api/memory?project=${encodeURIComponent(project)}`)
    if (project !== S.project) return
    adoptMemory(res)
  } catch (err) { if (project === S.project) S.mem = { error: err.message } }
  if (S.tab === 'memory' || S.tab === 'roles') renderSettings()
}

function adoptMemory(res) {
  S.mem = res
  S.memDraft = clone(res.machine)
  S.memNotes = {}
  const roles = res.roles.map((r) => r.role)
  if (!roles.includes(S.memRole)) S.memRole = roles.includes('builder') ? 'builder' : roles[0]
}

// What GitHub says about the repo (gh, cached for ten minutes on the board).
async function loadPrivacy() {
  const project = S.project
  try {
    const res = await api(`api/privacy?project=${encodeURIComponent(project)}&live=1`)
    if (project !== S.project) return
    S.privacy = res
    S.privacyLive = true
    if (S.tab === 'project') renderSettings()
  } catch (err) { if (S.tab === 'project') sMsg(err.message, 'bad') }
}

// Tailscale on the machine hosting this board: read only, never signs in or changes Serve.
async function loadTailnet() {
  try {
    S.tn = await api('api/tailnet')
  } catch (err) { S.tn = { state: 'failed', label: 'Couldn’t check Tailscale', detail: err.message } }
  if (S.tab === 'machine') renderSettings()
}

async function loadBackups() {
  const project = S.project
  try {
    const res = await api(`api/backups/status?project=${encodeURIComponent(project)}&live=1`)
    if (project !== S.project) return
    S.backups = res
    if (S.tab === 'project') renderSettings()
  } catch (err) { if (S.tab === 'project') sMsg(err.message, 'bad') }
}

async function loadProviders(live) {
  const project = S.project
  try {
    const res = await api(`api/providers?project=${encodeURIComponent(project)}&live=${live ? 1 : 0}`)
    if (project !== S.project) return
    S.providers = res.providers
    S.currentModels = res.current || null
    S.providersLive = live
    if (S.tab === 'roles' || S.tab === 'providers') renderSettings()
  } catch (err) { if (S.tab === 'providers') sMsg(err.message, 'bad') }
}

// What this PC has (claude, codex, opencode, aider, Ollama), from each CLI's own
// read-only status. An older board without /api/detect just shows nothing.
async function loadDetect() {
  const project = S.project
  S.detecting = true
  if (S.tab === 'providers') renderSettings()
  try {
    const q = S.ollamaUrl ? `&ollama_url=${encodeURIComponent(S.ollamaUrl)}` : ''
    const res = await api(`api/detect?project=${encodeURIComponent(project)}${q}`)
    if (project !== S.project) return
    S.detect = res
    const ol = res.providers.find((p) => p.kind === 'ollama')
    if (ol && !S.ollamaUrl) S.ollamaUrl = ol.url || ''
  } catch (err) { if (project === S.project) S.detect = { error: err.message, providers: [] } }
  S.detecting = false
  if (S.tab === 'roles' || S.tab === 'providers') renderSettings()
}

// OpenRouter's catalogue with prices, cached a day on this machine.
async function loadOpenRouter(refresh) {
  const project = S.project
  S.orBusy = true
  if (S.tab === 'providers') renderSettings()
  try {
    const res = await api(`api/openrouter/models?project=${encodeURIComponent(project)}${refresh ? '&refresh=1' : ''}`)
    if (project !== S.project) return
    S.or = res
    if (refresh && res.configured && !res.error) {
      const sync = await api('api/openrouter/sync-prices', { project })
      adoptServerConfig(sync)
      sMsg(sync.written.length ? `Refreshed ${res.count} models; prices synced for ${sync.written.join(', ')}` : `Refreshed ${res.count} models`, 'good')
    } else if (refresh && res.error) sMsg(res.error, 'bad')
  } catch (err) { if (project === S.project) S.or = { error: err.message, models: [] } }
  S.orBusy = false
  if (S.tab === 'roles' || S.tab === 'providers') renderSettings()
}

// The server changed config.json (synced prices, added providers): take its
// copy as the saved one, and carry the same change into your unsaved draft.
function adoptServerConfig(res) {
  if (!res?.version || !res.config) return
  const wasDirty = dirty()
  if (res.config.prices_usd_per_mtok) {
    S.draft.prices_usd_per_mtok = { ...(S.draft.prices_usd_per_mtok || {}) }
    for (const [k, v] of Object.entries(res.config.prices_usd_per_mtok)) if (v?.source === 'openrouter') S.draft.prices_usd_per_mtok[k] = v
  }
  for (const [k, v] of Object.entries(res.config.providers || {})) {
    if (!S.draft.providers?.[k]) { S.draft.providers = S.draft.providers || {}; S.draft.providers[k] = v }
  }
  S.data.config = res.config
  S.data.version = res.version
  if (!wasDirty) S.draft = clone(res.config)
}

const money2 = (n) => (n == null ? '?' : n >= 10 ? `$${Math.round(n)}` : `$${Number(n.toPrecision(3))}`)
function orPriceMap() {
  const m = new Map()
  for (const x of S.or?.models || []) m.set(x.id, x.prices || {})
  return m
}
function priceLabel(p) {
  if (!p || p.input == null || p.output == null) return ''
  return p.input === 0 && p.output === 0 ? 'free' : `${money2(p.input)}/${money2(p.output)} per M`
}

function renderDetect() {
  if (!S.detect && !S.detecting) return ''
  let html = '<div class="detect"><h3>Detect on this PC</h3>'
  if (!S.detect) return html + '<p class="s-note">Looking for claude, codex, opencode and Ollama…</p></div>'
  if (S.detect.error) html += `<p class="s-note">${esc(S.detect.error)}</p>`
  for (const p of S.detect.providers) {
    const up = p.kind === 'ollama' ? p.running : p.installed
    const badges = [p.kind === 'ollama'
      ? (p.running ? '<span class="badge good">running</span>' : p.running === false ? '<span class="badge warn">not answering</span>' : '')
      : (p.installed ? '<span class="badge good">installed</span>' : '<span class="badge">not found</span>')]
    if (p.signed_in === true) badges.push('<span class="badge good">signed in</span>')
    if (p.signed_in === false) badges.push('<span class="badge warn">not signed in</span>')
    const can = p.suggested_conf && up && !p.already_configured
    const action = p.name === 'claude' ? '<span class="badge">built in</span>'
      : p.already_configured ? `<span class="badge">Added${p.configured_as && p.configured_as !== p.name ? ` as ${esc(p.configured_as)}` : ''}</span>`
      : can ? `<button class="btn primary" data-detadd="${esc(p.name)}">Add</button>` : ''
    html += `<div class="drow" data-drow="${esc(p.name)}"><span class="v ${up ? 'good' : ''}"></span><b>${esc(p.name)}</b>${badges.join('')}
      <span class="num">${(p.models || []).length} model${(p.models || []).length === 1 ? '' : 's'}</span>${action}
      <div class="detail">${esc(p.detail || '')}</div>${p.fix ? `<div class="detail">next: <code>${esc(p.fix)}</code></div>` : ''}`
    if (p.kind === 'ollama') {
      html += `<div class="row" style="flex-basis:100%;display:flex;gap:8px;margin-top:6px">
        <input class="inp" style="flex:1 1 220px" data-ollamaurl spellcheck="false" placeholder="http://localhost:11434" value="${esc(S.ollamaUrl || p.url || '')}" aria-label="Ollama URL">
        <button class="btn" data-detagain ${S.detecting ? 'disabled' : ''}>${S.detecting ? 'Detecting…' : 'Detect again'}</button></div>`
      if (p.already_configured && p.configured_url && p.url && p.configured_url !== p.url) html += `<div class="hint">Your config points ${esc(p.configured_as)} at ${esc(p.configured_url)}; change base_url under “Edit ${esc(p.configured_as)}’s settings” to use ${esc(p.url)}/v1.</div>`
      if (p.hint) html += `<div class="hint" data-wslhint>${esc(p.hint)}</div>`
    }
    html += '</div>'
  }
  if (S.or?.configured) {
    html += `<div class="drow" data-drow="openrouter"><span class="v ${S.or.count ? 'good' : ''}"></span><b>${esc(S.or.provider)}</b>
      <span class="badge">OpenRouter</span><span class="num">${S.or.count || 0} models</span>
      <button class="btn" data-orrefresh ${S.orBusy ? 'disabled' : ''}>${S.orBusy ? 'Refreshing…' : 'Refresh models'}</button>
      <div class="detail">${S.or.fetched_at ? `last fetched ${esc(S.or.fetched_at.replace('T', ' ').replace('Z', ' UTC'))}` : 'not fetched yet'}${S.or.error ? ` · ${esc(S.or.error)}` : ''}. Prices for the models your roles use are copied into prices_usd_per_mtok when you save or refresh.</div></div>`
  }
  return html + '<p class="s-note">Found from each CLI’s own status; nothing here signs you in. Add puts the provider under config.json providers.</p></div>'
}

function renderSettings() {
  $('s-tabs').innerHTML = TABS.map(([k, label]) =>
    `<button class="role-btn ${S.tab === k ? 'on' : ''}" data-stab="${k}">${label}</button>`).join('')
  const body = $('s-body')
  const keep = body.scrollTop
  if (!S.data) { body.innerHTML = ''; sFoot(); return }
  body.innerHTML = { project: renderProjectTab, roles: () => renderRolesTab() + renderMemoryAccess(), providers: renderProvidersTab,
    output: renderOutputTab, adaptive: () => renderFormTab(['adaptive']), memory: renderMemoryTab,
    machine: renderMachineTab, general: renderGeneralTab, json: renderJsonTab }[S.tab]()
  body.scrollTop = keep
  sFoot()
}

// Models a role can pick: Claude's, the models this project already uses, and
// what each provider lists (Ollama's pulled models, OpenRouter's catalogue).
function modelOptions(current) {
  const groups = new Map()
  const add = (ref) => {
    ref = normRef(ref)
    if (ref === 'current') return  // its own option, above the providers
    const p = ref.split(':')[0]
    if (!groups.has(p)) groups.set(p, new Set())
    groups.get(p).add(ref)
  }
  for (const p of S.providers || []) for (const m of p.models || []) add(m)
  for (const p of S.detect?.providers || []) for (const m of p.models || []) add(m)
  if (S.or?.configured) for (const m of S.or.models || []) add(`${S.or.provider}:${m.id}`)
  for (const slot of S.data.slots) for (const r of chainOf(getAt(S.draft, slot.path))) add(r)
  if (current) add(current)
  return groups
}

function modelSelect(current, attrs) {
  const groups = modelOptions(current)
  const cur = current ? normRef(current) : ''
  const known = new Set(['claude', ...Object.keys(S.draft.providers || {})])
  const prices = S.or?.configured ? orPriceMap() : null
  let html = `<select class="sel" ${attrs}>`
  if (!current) html += '<option value="" selected>Add a fallback…</option>'
  html += `<option value="current" ${cur === 'current' ? 'selected' : ''}>current · this CLI session’s model</option>`
  const nowOn = (p) => {  // what a CLI's "current" is set to now, where its settings say
    const type = p === 'claude' ? 'claude' : S.draft.providers?.[p]?.type
    const m = type === 'claude' ? S.currentModels?.claude : type === 'codex-cli' ? S.currentModels?.codex : undefined
    return type === 'claude' || type === 'codex-cli' ? ` · ${m ? `now ${m}` : 'its default'}` : ' · its own setting'
  }
  for (const [p, refs] of groups) {
    const priced = prices && p === S.or.provider
    const label = known.has(p) ? p : `${p} (not added yet: Providers, Add)`
    html += `<optgroup label="${esc(label)}">` + [...refs].slice(0, 800).map((r) => {
      const id = r.slice(p.length + 1)
      const tag = priced ? priceLabel(prices.get(id)) : ''
      const label = id === 'current' ? `current${nowOn(p)}` : id
      return `<option value="${esc(r)}" ${r === cur ? 'selected' : ''}>${esc(label)}${tag ? ` · ${esc(tag)}` : ''}</option>`
    }).join('') + '</optgroup>'
  }
  html += '<option value="__other">Another model…</option></select>'
  return html
}

function renderRolesTab() {
  let group = null
  let html = '<p class="s-note">Each role runs on the first model; the rest are fallbacks, tried in order when one fails. Adaptive can still step the builder up (see Adaptive). <b>current</b> follows the model of the CLI session running the factory, like a Claude Code agent set to inherit; <i>claude:current</i> or <i>codex:current</i> pin it to that CLI’s own model.</p>'
  S.data.slots.forEach((slot, i) => {
    if (slot.group !== group) { group = slot.group; html += `<div class="s-group">${esc(group)}</div>` }
    const chain = chainOf(getAt(S.draft, slot.path))
    const fallbacks = chain.slice(1).map((r, j) => `<span class="then">then</span><span class="fb">${esc(normRef(r))}<button title="Remove" data-fbdel="${i}:${j + 1}">×</button></span>`).join('')
    html += `<div class="srow"><div class="lbl">${esc(slot.label)}<small>${esc(slot.path.join('.'))}</small></div>
      <div class="chain">${modelSelect(chain[0] || '', `data-slot="${i}" data-pos="0" aria-label="${esc(slot.label)} model"`)}
      ${fallbacks}${modelSelect('', `data-slot="${i}" data-pos="new" aria-label="Add a fallback for ${esc(slot.label)}"`)}</div></div>`
  })
  if (!S.providersLive) html += '<p class="s-note">Looking up the models each provider offers…</p>'
  return html
}

function setChain(slot, chain) {
  setAt(S.draft, slot.path, chain.length === 1 ? chain[0] : chain)
}

function keyRow(p) {
  const k = p.key
  if (!k) return ''
  const state = k.set ? `Key ${esc(k.masked)} (${k.from === 'environment' ? `from $${esc(k.name)} in your environment` : 'saved on this machine'})` : `No key yet (${esc(k.name)})`
  return `<div class="detail">${state}</div>
    <div class="row"><input class="inp" type="password" autocomplete="off" spellcheck="false" placeholder="Paste a key for ${esc(p.name)}" data-keyin="${esc(p.name)}">
    <button class="btn" data-keysave="${esc(p.name)}">Save key</button>
    ${k.set && k.from === 'saved' ? `<button class="btn bad" data-keydel="${esc(p.name)}">Remove</button>` : ''}</div>`
}

// A CLI's own sign-in, running on the board: its output, any link it prints,
// and a box for a code it asks for.
function loginPanel(login) {
  return `<pre>${esc(login.output || 'Starting…')}</pre><div class="row">
    ${login.urls.map((u) => `<a class="btn" href="${esc(u)}" target="_blank" rel="noopener noreferrer">Open sign-in page ↗</a>`).join('')}
    ${login.running ? `<input class="inp" placeholder="Paste the code it asks for" data-codein="${esc(login.id)}">
      <button class="btn" data-codesend="${esc(login.id)}">Send</button>
      <button class="btn" data-logincancel="${esc(login.id)}">Cancel</button>` : `<span class="detail">${login.exit === 0 ? 'Finished.' : `Stopped (exit ${esc(login.exit)}).`}</span>`}</div>`
}

function renderProvidersTab() {
  if (!S.providers) return renderDetect() + '<p class="s-note">Checking providers…</p>'
  let html = renderDetect() + '<p class="s-note">Keys and sign-ins stay on this machine (~/.factory/secrets.json, or each CLI’s own login). They never go into config.json or the project.</p>'
  for (const p of S.providers) {
    const tone = p.ready ? 'good' : p.connect === 'none' ? '' : 'stop'
    const login = S.logins[p.name]
    html += `<div class="pcard"><div class="top"><span class="v ${tone}"></span><b>${esc(p.name)}</b><span class="num">${esc(p.type)}</span></div>
      <div class="detail">${esc(p.detail || '')}</div>`
    if (p.connect === 'cli-login') {
      html += `<div class="row"><button class="btn ${p.ready ? '' : 'primary'}" data-login="${esc(p.name)}">${p.ready ? 'Sign in again' : 'Sign in'}</button>
        <span class="detail">Uses ${esc(p.binary)}’s own sign-in.</span></div>`
      if (login) html += loginPanel(login)
    } else if (p.connect === 'oauth-openrouter') {
      html += `<div class="row"><button class="btn ${p.ready ? '' : 'primary'}" data-oauth="${esc(p.name)}">${p.ready ? 'Connect again' : 'Connect with OpenRouter'}</button>
        <span class="detail">OpenRouter makes a key for the factory and sends it back here.</span></div>` + keyRow(p)
    } else if (p.connect === 'key') {
      html += keyRow(p)
    } else if (p.connect === 'own-config' && p.hint) {
      html += `<div class="detail">To sign in, run <code>${esc(p.hint)}</code> in a terminal.</div>`
    }
    const models = p.models || []
    if (p.connect === 'local' && models.length) {
      html += `<div class="models">${models.map((m) => `<span>${esc(m.slice(p.name.length + 1))}</span>`).join('')}</div>`
    }
    if (p.type !== 'claude') {
      html += `<details ${S.openDetails === p.name ? 'open' : ''} data-pdetails="${esc(p.name)}"><summary>Edit ${esc(p.name)}’s settings</summary>
        <div class="form">${formRows(S.draft.providers?.[p.name] || {}, ['providers', p.name])}</div></details>`
    }
    html += '</div>'
  }
  return html + '<p class="s-note">Add a provider in the JSON tab under providers; it shows here once saved.</p>'
}

function renderGeneralTab() {
  const rest = Object.fromEntries(Object.entries(S.draft).filter(([k]) => !OWN_TABS.has(k)))
  return `<p class="s-note">Everything else in config.json. Roles, reviewers, providers, adaptive and memory have their own tabs.</p><div class="form">${formRows(rest, [])}</div>`
}

function renderJsonTab() {
  return `<p class="s-note">The whole file. Edit, then press Use this JSON; Save writes it.</p>
    <textarea class="inp json-edit" id="s-json" spellcheck="false">${esc(JSON.stringify(S.draft, null, 2))}</textarea>
    <div class="row" style="margin-top:8px"><button class="btn" id="s-json-apply">Use this JSON</button></div>`
}

async function saveSettings() {
  S.saving = true; sFoot(); sMsg('Saving…')
  try {
    const res = await api('api/settings', { project: S.project, version: S.data.version, config: S.draft })
    S.data.version = res.version
    S.data.config = clone(S.draft)
    if (res.config) { S.data.config = res.config; S.draft = clone(res.config) }
    const synced = res.synced?.length ? ` OpenRouter prices synced for ${res.synced.join(', ')}.` : ''
    sMsg(res.warnings.length ? `Saved.${synced} ${res.warnings.join(' · ')}` : `Saved to ${S.data.file}.${synced}`, res.warnings.length ? 'warn' : 'good')
    if (S.tab === 'roles' || S.tab === 'providers' || synced) renderSettings()
  } catch (err) { sMsg(err.message, 'bad') }
  S.saving = false
  sFoot()
}

function fieldValue(el) {
  const kind = el.dataset.kind
  if (kind === 'bool') return el.checked
  if (kind === 'number') { const n = Number(el.value); if (el.value === '' || Number.isNaN(n)) throw new Error('needs a number'); return n }
  if (kind === 'lines') return el.value.split('\n').map((x) => x.trim()).filter(Boolean)
  if (kind === 'json') return JSON.parse(el.value)
  if (kind === 'optstr') return el.value.trim() || undefined // empty: drop the key, use the default
  return el.value === '' && el.placeholder === 'none' ? null : el.value
}
