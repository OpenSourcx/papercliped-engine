// The Output and Machine tabs.

function renderOutputTab() {
  const styles = S.data.styles || {}
  const names = Object.keys(styles)
  if (!names.length) return '<p class="s-note">No styles found (factory/styles.json). Update the factory to get them.</p>'
  const cur = S.draft.output?.style || 'full'
  const byRole = S.draft.output?.by_role || {}
  let html = `<p class="s-note">How agents write the prose in their files: summaries, notes, the PR’s description. Every heading, first line and machine-read line stays exactly as each agent’s instructions say, because the factory reads those; a style changes only the words under them.</p>
    <div class="s-group">Default for every agent <small style="text-transform:none;letter-spacing:0">(output.style)</small></div>
    <div class="pick-grid">${names.map((k) => `<button class="pick-card ${k === cur ? 'on' : ''}" data-style="${esc(k)}" aria-pressed="${k === cur}">
      <b>${esc(styles[k].label || k)}</b><span>${esc(styles[k].blurb || '')}</span><small>${esc(k)}</small></button>`).join('')}</div>
    <div class="s-group">Per role <small style="text-transform:none;letter-spacing:0">(output.by_role)</small></div>`
  for (const r of S.data.style_roles || []) {
    const v = byRole[r] || ''
    html += `<div class="srow"><div class="lbl">${esc(r)}<small>output.by_role.${esc(r)}</small></div><div>
      <select class="sel" data-rolestyle="${esc(r)}" aria-label="${esc(r)} style">
        <option value="" ${v ? '' : 'selected'}>Same as default (${esc(styles[cur]?.label || cur)})</option>
        ${names.map((k) => `<option value="${esc(k)}" ${k === v ? 'selected' : ''}>${esc(styles[k].label || k)}</option>`).join('')}
        ${v && !styles[v] ? `<option value="${esc(v)}" selected>${esc(v)} (not in styles.json)</option>` : ''}
      </select></div></div>`
  }
  return html + '<p class="s-note">Add your own style in factory/styles.json; it shows here.</p>'
}

// ---- Machine: who this board serves -----------------------------------------
function renderMachineTab() {
  const m = S.machine
  if (!m) return '<p class="s-note">This board is older than the Machine tab. Update the factory to get it.</p>'
  const modes = [
    ['self', 'Self serve', 'This device serves its own board, on localhost only. Your phone and other devices can’t open it.'],
    ['connected', 'Connected serve', 'This device is the main host. Your phone and other devices reach its board over your private tailnet (the tailnet plugin).'],
  ]
  return `<p class="s-note">A setting of this machine, not of the project (~/.factory/board.json). It’s saved as soon as you pick it and works at once, without a restart.</p>
    <div class="pick-grid two">${modes.map(([k, label, text]) => `<button class="pick-card ${m.serve === k ? 'on' : ''}" data-serve="${k}" aria-pressed="${m.serve === k}">
      <b>${label}</b><span>${text}</span></button>`).join('')}</div>
    ${serviceCard(m.service)}
    <p class="s-note">Connected serve is the mode you picked. Whether your phone can really reach the board shows below.</p>
    ${m.plugin ? tailnetCard(S.tn) : '<p class="s-note">This install has no tailnet plugin. Update the factory to share the board on your tailnet.</p>'}`
}

// Whether the board starts by itself. Changing it here never stops the board you are looking at.
function serviceCard(s) {
  if (!s) return ''
  const body = s.unavailable ? `<div class="detail">Not possible here: ${esc(s.unavailable)}.</div>`
    : `<div><b>${s.on ? 'Starts when you sign in' : 'Doesn’t start by itself'}</b>
        <button class="btn" data-service="${s.on ? 'off' : 'on'}">${s.on ? 'Turn off' : 'Turn on'}</button></div>
      <div class="detail">${s.on && s.project ? `Runs from ${esc(s.project)}. ` : ''}Takes effect the next time you sign in; this board keeps running. To stop or start it now: <code>factory/bin/board service disable</code> or <code>enable</code>.</div>`
  return `<div class="srow" style="margin-top:12px"><div class="lbl">Start the board by itself<small>a service of your account</small></div><div>${body}</div></div>`
}

// Sharing on your private tailnet: the real state, apart from the mode.
function tailnetCard(n) {
  if (!n) return '<div class="srow"><div class="lbl">Tailnet sharing</div><div class="detail">Checking Tailscale on this machine…</div></div>'
  const tone = { reachable: 'good', off: '', route_only: 'warn', unreachable: 'warn', restart: 'warn',
    not_installed: '', not_running: 'warn', signed_out: 'warn', funnel: 'stop', conflict: 'stop', failed: 'stop' }[n.state] ?? ''
  const busy = S.tnBusy
  const portBox = ['conflict', 'funnel', 'off'].includes(n.state) || (n.state === 'route_only' && !n.enabled)
  let html = `<div class="srow" style="margin-top:12px"><div class="lbl">Tailnet sharing<small>${esc(n.host_label || '')}${n.via_windows ? ', Windows Tailscale app' : ''}</small></div>
    <div><div><span class="dot ${tone}"></span> <b>${esc(n.label || '')}</b></div>
      ${n.detail ? `<div class="detail">${esc(n.detail)}</div>` : ''}`
  if (n.state === 'reachable' && n.url) {
    html += `<div style="margin-top:6px;display:flex;gap:6px;align-items:center;flex-wrap:wrap">
      <code style="user-select:all">${esc(n.url)}</code>
      <button class="btn" data-tncopy="${esc(n.url)}">Copy link</button></div>
      <div class="detail">Opens for: ${esc((n.allow || []).join(', ') || 'nobody yet')}. Private to your tailnet, never public.</div>`
  }
  if (n.sign_in && n.enabled) {
    const must = n.sign_in === 'required'
    html += `<div style="margin-top:8px;display:flex;gap:6px;align-items:center;flex-wrap:wrap">
      <span><b>Sign in with GitHub:</b> ${must ? 'required on every device' : 'optional'}</span>
      <button class="btn" data-tn="${must ? 'sign-in-optional' : 'sign-in-required'}" ${busy ? 'disabled' : ''}>${must ? 'Make it optional' : 'Require it'}</button></div>
      <div class="detail">${must ? 'A phone shows nothing until its person signs in there, once.' : 'Require it to have every answer from a phone recorded under a checked GitHub account.'}</div>`
  }
  if (n.next) html += `<div class="detail" style="margin-top:6px"><b>Next:</b> ${esc(n.next)}</div>`
  if (n.error) html += `<div class="detail" style="margin-top:6px;color:var(--human)">${esc(n.error)}</div>`
  html += '<div style="margin-top:8px;display:flex;gap:6px;align-items:center;flex-wrap:wrap">'
  if (n.can_enable) {
    if (portBox) html += `<label class="detail">HTTPS port <input id="tn-port" type="number" min="1" max="65535" value="${esc(String(n.https_port || 8443))}" style="width:80px"></label>`
    html += `<button class="btn primary" data-tn="enable" ${busy ? 'disabled' : ''}>${busy === 'enable' ? 'Enabling and checking the link…' : n.state === 'off' ? 'Enable sharing' : 'Enable and check'}</button>`
  } else if (portBox && ['conflict', 'funnel'].includes(n.state)) {
    html += `<label class="detail">HTTPS port <input id="tn-port" type="number" min="1" max="65535" value="${esc(String(n.https_port || 8443))}" style="width:80px"></label>
      <button class="btn" data-tn="enable" ${busy ? 'disabled' : ''}>Use this port</button>`
  }
  if (n.can_disable || n.enabled) html += `<button class="btn" data-tn="disable" ${busy ? 'disabled' : ''}>${busy === 'disable' ? 'Removing Factory’s route…' : 'Disable sharing'}</button>`
  html += `<button class="btn" data-tncheck ${busy ? 'disabled' : ''}>Check again</button></div>`
  return html + `<div class="detail" style="margin-top:6px">Enable starts a private Tailscale Serve route for this board and checks the HTTPS link before it says Sharing on. Disable removes only Factory’s route. Neither touches Funnel, your tailnet’s access rules or your Tailscale sign-in.</div></div></div>`
}

// What factorylib/schema.py says about the setting at this path; * in its keys stands for any name.
function aboutSetting(path) {
  const found = Object.entries(S.data.schema || {}).find(([key]) => {
    const parts = key.split('.')
    return parts.length === path.length && parts.every((x, i) => x === '*' || x === path[i])
  })
  return found ? `<small class="about" title="${esc(found[1].kind)}">${esc(found[1].about)}</small>` : ''
}

// A form for any part of config.json: switches for true/false, number and text
// boxes, one line per item for lists, and JSON for anything deeper.
function formRows(obj, path) {
  let html = ''
  for (const [k, v] of Object.entries(obj)) {
    const p = [...path, k]
    const id = esc(JSON.stringify(p))
    const lbl = `<div class="lbl">${esc(k)}<small>${esc(p.join('.'))}</small>${aboutSetting(p)}</div>`
    if (v !== null && typeof v === 'object' && !Array.isArray(v)) {
      html += `<div class="s-group">${esc(p.join('.'))}</div><div class="nest">${formRows(v, p)}</div>`
    } else if (typeof v === 'boolean') {
      html += `<div class="srow">${lbl}<div><input type="checkbox" data-field='${id}' data-kind="bool" ${v ? 'checked' : ''}></div></div>`
    } else if (typeof v === 'number') {
      html += `<div class="srow">${lbl}<div><input class="inp" type="number" step="any" data-field='${id}' data-kind="number" value="${esc(v)}"></div></div>`
    } else if (Array.isArray(v) && v.every((x) => typeof x === 'string' || typeof x === 'number')) {
      html += `<div class="srow">${lbl}<div><textarea class="inp" rows="${Math.max(2, v.length)}" data-field='${id}' data-kind="lines" placeholder="one per line">${esc(v.join('\n'))}</textarea></div></div>`
    } else if (typeof v === 'string' || v === null) {
      html += `<div class="srow">${lbl}<div><input class="inp" data-field='${id}' data-kind="string" value="${esc(v ?? '')}" placeholder="${v === null ? 'none' : ''}"></div></div>`
    } else {
      html += `<div class="srow">${lbl}<div><textarea class="inp" data-field='${id}' data-kind="json">${esc(JSON.stringify(v, null, 2))}</textarea></div></div>`
    }
  }
  return html || '<p class="s-note">Nothing here yet. Add keys in the JSON tab.</p>'
}

function renderFormTab(path) {
  const v = getAt(S.draft, path)
  const note = path[0] === 'adaptive'
    ? 'How models fit the job: by_risk and by_size change a role’s models when a job is routed; step_up moves the builder to a stronger model after a failed round. New keys go in the JSON tab.'
    : 'What the factory learns per project: review findings, gate failures and your feedback, given to agents as memory.md (factory/bin/memory). provider: local, or honcho to add a shared store on your Honcho server, with one workspace per project. The Honcho key goes under Providers (HONCHO_API_KEY), never here.'
  return `<p class="s-note">${note}</p><div class="form">${v && typeof v === 'object' ? formRows(v, path) : '<p class="s-note">Not in this project’s config.json yet; add it in the JSON tab.</p>'}</div>`
}
