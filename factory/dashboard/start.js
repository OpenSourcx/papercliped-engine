// Starts the page, and polls while it is open.

$('chime').addEventListener('click', toggleChime)
chimeOn = soundState()
renderChime()

$('gear').addEventListener('click', () => openSettings())
$('signin').addEventListener('click', signInOrOut)
window.addEventListener('beforeunload', (e) => { if ($('settings').classList.contains('on') && dirty()) e.preventDefault() })

wide.addEventListener('change', () => { lastRender = ''; render() })

// Poll while the page is open. A hidden tab (a phone in a pocket) waits, and a
// slow poll over the tailnet never overlaps the next one.
let polling = false
async function tick() {
  if (document.hidden) return
  renderCompletionViews(hashParam('view') === 'history' ? 'history' : 'board')
  if (polling) return
  polling = true
  try { await poll() } finally { polling = false }
}
// A tab that was away missed polls: learn the worker states again without a sound.
document.addEventListener('visibilitychange', () => {
  if (document.hidden) { reseedClaims = true; return }
  tick()
})
loadSession().then(async () => {
  await tick()
  const want = hashParam('settings')
  if (want && SESSION?.settings) {
    history.replaceState(null, '', location.pathname + location.search)
    openSettings(TABS.some(([k]) => k === want) ? want : 'project')
  }
})
setInterval(tick, POLL_MS)
