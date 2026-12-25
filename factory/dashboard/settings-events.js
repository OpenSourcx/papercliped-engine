// What a change or a click in the settings window does.

$('settings').addEventListener('change', (e) => {
  const el = e.target
  if (memoryChange(el)) return
  if (el.id === 's-project') {
    if (dirty() && !confirm(`Drop your unsaved changes to ${S.project}?`)) { el.value = S.project; return }
    S.project = el.value
    S.logins = {}
    S.cz = null
    clearTimeout(czTimer)
    return loadSettings()
  }
  if (el.dataset.ollamaurl !== undefined) { S.ollamaUrl = el.value.trim(); return loadDetect() }
  if (el.dataset.slot !== undefined) {
    const slot = S.data.slots[Number(el.dataset.slot)]
    let ref = el.value
    if (ref === '__other') {
      ref = (prompt('Model, as provider:model (claude:opus, codex:gpt-5-codex, ollama:qwen2.5-coder:32b)') || '').trim()
      if (!ref) return renderSettings()
    }
    if (!ref) return
    const chain = chainOf(getAt(S.draft, slot.path)).map(normRef)
    if (el.dataset.pos === 'new') { if (!chain.includes(normRef(ref))) chain.push(ref) } else chain[0] = ref
    setChain(slot, chain)
    sMsg('')
    return renderSettings()
  }
  if (el.dataset.field) {
    try {
      setAt(S.draft, JSON.parse(el.dataset.field), fieldValue(el))
      el.style.borderColor = ''
      sMsg('')
      if (el.dataset.rerender !== undefined) return renderSettings()
    } catch (err) { el.style.borderColor = 'var(--human)'; sMsg(`${JSON.parse(el.dataset.field).join('.')}: ${err.message}`, 'bad') }
    sFoot()
  }
  if (el.dataset.rolestyle) {
    const r = el.dataset.rolestyle
    S.draft.output = S.draft.output || {}
    const by = { ...(S.draft.output.by_role || {}) }
    if (el.value) by[r] = el.value; else delete by[r]
    if (Object.keys(by).length) S.draft.output.by_role = by; else delete S.draft.output.by_role
    if (!Object.keys(S.draft.output).length) delete S.draft.output
    sMsg('')
    return renderSettings()
  }
})
$('settings').addEventListener('toggle', (e) => {
  if (e.target.dataset?.pdetails) S.openDetails = e.target.open ? e.target.dataset.pdetails : null
}, true)

async function pollLogin(id) {
  const login = Object.values(S.logins).find((l) => l.id === id)
  if (!login || !$('settings').classList.contains('on')) return
  try {
    const state = await api(`api/login?project=${encodeURIComponent(S.project)}&id=${encodeURIComponent(id)}`)
    const focused = document.activeElement?.dataset?.codein === id ? document.activeElement.value : null
    S.logins[state.provider] = state
    if (S.tab === 'providers' || S.tab === 'project') renderSettings()
    if (focused !== null) { const el = document.querySelector(`[data-codein="${id}"]`); if (el) { el.value = focused; el.focus() } }
    if (state.running) setTimeout(() => pollLogin(id), 1200)
    else if (state.provider.startsWith('drive:')) loadBackups()
    else loadProviders(true)
  } catch {}
}

$('settings').addEventListener('click', async (e) => {
  const t = e.target
  if (t.closest('[data-sclose]')) return closeSettings()
  const tab = t.closest('[data-stab]')
  if (tab) {
    S.tab = tab.dataset.stab; $('s-body').scrollTop = 0
    if (S.tab === 'machine' && !S.tnBusy) loadTailnet()
    return renderSettings()
  }
  const fb = t.closest('[data-fbdel]')
  if (fb) {
    const [i, j] = fb.dataset.fbdel.split(':').map(Number)
    const slot = S.data.slots[i]
    const chain = chainOf(getAt(S.draft, slot.path))
    chain.splice(j, 1)
    setChain(slot, chain)
    return renderSettings()
  }
  if (await memoryClick(t)) return
  if (t.id === 's-save') return saveSettings()
  if (t.id === 's-revert') { S.draft = clone(S.data.config); sMsg(''); return renderSettings() }
  if (t.id === 's-json-apply') {
    try {
      const next = JSON.parse($('s-json').value)
      const check = await api('api/check', { config: next })
      if (check.errors.length) return sMsg(check.errors.join(' · '), 'bad')
      S.draft = next
      sMsg(check.warnings.length ? check.warnings.join(' · ') : 'Ready to save', check.warnings.length ? 'warn' : '')
      return renderSettings()
    } catch (err) { return sMsg(`JSON: ${err.message}`, 'bad') }
  }
  const name = (attr) => t.closest(`[${attr}]`)?.getAttribute(attr)
  const style = t.closest('[data-style]')
  if (style) {
    S.draft.output = { ...(S.draft.output || {}), style: style.dataset.style }
    sMsg('')
    return renderSettings()
  }
  try {
    if (t.closest('[data-detagain]')) {
      const input = document.querySelector('[data-ollamaurl]')
      if (input) S.ollamaUrl = input.value.trim()
      return loadDetect()
    }
    if (t.closest('[data-orrefresh]')) return loadOpenRouter(true)
    if (name('data-detadd')) {
      const n = name('data-detadd')
      const res = await api('api/detect/add', { project: S.project, names: [n], ollama_url: S.ollamaUrl || undefined })
      if (res.added.length) {
        const wasDirty = dirty()
        S.data.config.providers = { ...(S.data.config.providers || {}), ...res.providers }
        S.draft.providers = { ...(S.draft.providers || {}), ...res.providers }
        S.data.version = res.version
        if (!wasDirty) S.draft = clone(S.data.config)
        sMsg(`Added ${res.added.join(', ')} under providers in config.json`, 'good')
      } else sMsg(res.skipped.map((x) => `${x.name}: ${x.why}`).join(' · ') || 'Nothing to add', 'warn')
      loadProviders(true)
      return loadDetect()
    }
    const tnb = t.closest('[data-tn]')
    if (tnb) {
      const action = tnb.dataset.tn
      if (action === 'disable' && !confirm('Stop sharing this board on your tailnet? Only Factory’s own Tailscale Serve route is removed.')) return
      const port = $('tn-port')?.value
      S.tnBusy = action; renderSettings()
      try {
        S.tn = await api('api/tailnet', { action, ...(action === 'enable' && port ? { https_port: port } : {}) })
        if (S.tn.ok) sMsg(S.tn.message || (action === 'enable' ? 'Sharing on' : 'Sharing off'), 'good')
        else sMsg(S.tn.error || S.tn.label, 'bad')
      } catch (err) { sMsg(err.message, 'bad') } finally { S.tnBusy = false }
      try { S.machine = await api('api/machine') } catch {}
      return renderSettings()
    }
    if (t.closest('[data-tncheck]')) { S.tn = null; renderSettings(); return loadTailnet() }
    const cp = t.closest('[data-tncopy]')
    if (cp) {
      try { await navigator.clipboard.writeText(cp.dataset.tncopy); sMsg('Link copied', 'good') }
      catch { sMsg('Select the link and copy it', 'warn') }
      return
    }
    const auto = t.closest('[data-service]')
    if (auto) {
      S.machine = await api('api/machine', { service: auto.dataset.service === 'on' })
      sMsg(S.machine.service.on ? 'The board starts when you sign in now.' : 'The board doesn’t start by itself any more.', 'good')
      return renderSettings()
    }
    const serve = t.closest('[data-serve]')
    if (serve) {
      S.machine = await api('api/machine', { serve: serve.dataset.serve })
      sMsg(`This machine is in ${S.machine.serve === 'self' ? 'self' : 'connected'} serve now.`, 'good')
      loadTailnet()
      return renderSettings()
    }
    if (t.closest('[data-privacyapply]')) {
      const res = await api('api/privacy/apply', { project: S.project })
      S.privacy = { ...res.privacy, detected: res.privacy.detected ?? S.privacy?.detected }
      const did = [...res.added.map((l) => `ignored ${l}`), ...res.untracked.map((p) => `stopped tracking ${p}`)]
      sMsg(did.length ? `${did.join(' · ')}. Nothing committed: check git status, then commit .gitignore.` : 'Nothing to change: git already matches.', 'good')
      return renderSettings()
    }
    if (t.closest('[data-czlogin]')) return composioStart('login')
    if (t.closest('[data-czconnect]')) return composioStart('connect')
    if (t.closest('[data-czcheck]')) { S.cz = null; return loadBackups() }
    if (name('data-czuse')) {
      const res = await api('api/composio/use', { project: S.project, id: name('data-czuse') })
      S.data.version = res.version
      for (const c of [S.data.config, S.draft]) {
        c.backups = c.backups || {}
        c.backups.composio = { ...(c.backups.composio || {}), connected_account_id: name('data-czuse') }
      }
      if (S.backups) S.backups.composio = res.status
      sMsg('Job backups will use that Google Drive account.', 'good')
      return renderSettings()
    }
    if (name('data-driveconnect')) {
      const state = await api('api/drive/login', { remote: name('data-driveconnect') })
      S.logins[state.provider] = state
      renderSettings()
      return pollLogin(state.id)
    }
    if (name('data-keysave')) {
      const p = name('data-keysave')
      const input = document.querySelector(`[data-keyin="${CSS.escape(p)}"]`)
      if (!input.value.trim()) return sMsg('Paste the key first', 'bad')
      await api('api/providers/key', { project: S.project, provider: p, key: input.value })
      input.value = ''
      sMsg(`Saved ${p}’s key on this machine`, 'good')
      return loadProviders(true)
    }
    if (name('data-keydel')) {
      const p = name('data-keydel')
      if (!confirm(`Remove ${p}’s saved key from this machine?`)) return
      await api('api/providers/key/remove', { project: S.project, provider: p })
      sMsg(`Removed ${p}’s key`, 'good')
      return loadProviders(true)
    }
    if (name('data-login')) {
      const p = name('data-login')
      const state = await api('api/providers/login', { project: S.project, provider: p })
      S.logins[p] = state
      renderSettings()
      return pollLogin(state.id)
    }
    if (name('data-codesend')) {
      const id = name('data-codesend')
      const input = document.querySelector(`[data-codein="${CSS.escape(id)}"]`)
      await api('api/login/input', { id, text: input.value })
      input.value = ''
      return
    }
    if (name('data-logincancel')) return api('api/login/cancel', { id: name('data-logincancel') })
    if (name('data-oauth')) {
      const win = window.open('', '_blank')  // opened now, so the browser doesn't block it
      const res = await api('api/providers/oauth', { project: S.project, provider: name('data-oauth') })
      if (win) { win.opener = null; win.location = res.url } else location.href = res.url
      sMsg('Finish in the OpenRouter tab; it comes back here with the key.')
    }
  } catch (err) { sMsg(err.message, 'bad') }
})
