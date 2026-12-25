// Handoff sound.
//
// A short two-tone chime, synthesized here with Web Audio: no file, no voice, no
// network. Off until someone turns it on, which is also the user activation a
// browser needs before anything may make a sound, and the preview they hear.
// The choice is this browser's, kept in localStorage.
//
// It plays only on a real handoff: a job that a *different worker* has taken over
// while the page is open. The identity it compares is the worker's own
// (factory/bin/runner declares it once per worker process and keeps it through every
// heartbeat and re-claim, and api/runner passes it through as claim_id), not the
// lease -- a worker that renews its lease, or retries, is the same worker and is
// silent.
//
// A job that has no worker for a poll or two -- between a worker leaving and the
// next one claiming -- does not erase what this page knew: the last worker it saw is
// remembered, so A → nobody → B still rings once when B appears. Forgetting at the
// gap is how a real handoff gets missed.
//
// Silent on: a repeated poll of the same worker; the same worker on a new lease or a
// retry; a queue or a dispatch with no worker; the first worker this page ever sees
// for a job; a reload, a reconnect or a tab coming back (the page relearns instead of
// ringing); and anything derived from a stage or a phase name. The visual status says
// everything the sound does.

const CHIME_KEY = 'factory.handoff-sound'
let chimeOn = false
let audio = null                 // an AudioContext, made on the first user gesture
// job key → { id, at }: the last worker this page actually saw on that job, kept
// across polls where the job has no worker at all.
let claims = new Map()
let reseedClaims = true          // after a load, a reconnect or a hidden tab: learn, don't chime
const HANDOFF_MEMORY_MS = 10 * 60 * 1000   // a job gone this long starts fresh

function soundState() {
  try { return localStorage.getItem(CHIME_KEY) === 'on' } catch { return false }
}

function saveSoundState(on) {
  try { localStorage.setItem(CHIME_KEY, on ? 'on' : 'off') } catch { /* private mode: this session only */ }
}

// Two short tones, a fourth apart, with a soft attack and a long decay: the calm
// cabin-intercom shape. Quiet on purpose (peak gain 0.06).
function playChime() {
  if (!chimeOn || !audio) return false
  if (audio.state === 'suspended') audio.resume()
  const t0 = audio.currentTime + 0.01
  const tone = (freq, at, len) => {
    const osc = audio.createOscillator()
    const gain = audio.createGain()
    osc.type = 'sine'
    osc.frequency.setValueAtTime(freq, t0 + at)
    gain.gain.setValueAtTime(0.0001, t0 + at)
    gain.gain.exponentialRampToValueAtTime(0.06, t0 + at + 0.02)
    gain.gain.exponentialRampToValueAtTime(0.0001, t0 + at + len)
    osc.connect(gain).connect(audio.destination)
    osc.start(t0 + at)
    osc.stop(t0 + at + len + 0.02)
  }
  tone(659.25, 0, 0.42)      // E5
  tone(493.88, 0.22, 0.60)   // B4
  return true
}

// Which jobs just changed hands. `before` is the last worker this page actually saw
// on each job, so a job it has never seen is not a handoff, and neither is the same
// worker seen again -- after a gap, a retry, or a renewed lease.
function handoffJobs(before, now, at) {
  const out = []
  for (const [key, row] of Object.entries(now || {})) {
    const id = row && row.claim_id ? row.claim_id : null
    const was = before.get(key)
    if (!id || row.state !== 'running') continue          // nobody is working on it
    if (!was || !was.id) continue                         // the first worker is not a handoff
    if (was.id === id) continue                           // the same worker, however long the gap
    if (at - was.at > HANDOFF_MEMORY_MS) continue         // too long ago to call it a handoff
    out.push(key)
  }
  return out
}

// Remember the last worker actually seen on each job. A poll where a job has no
// worker leaves what we knew alone: that gap is the middle of a handoff, not the end
// of one. Jobs that drop out of the payload are let go after a while.
function rememberClaims(now, at) {
  for (const [key, row] of Object.entries(now || {})) {
    if (row && row.claim_id) claims.set(key, { id: row.claim_id, at })
  }
  for (const [key, was] of [...claims]) {
    if (!(key in (now || {})) && at - was.at > HANDOFF_MEMORY_MS) claims.delete(key)
  }
}

// Called once per poll, after the worker states are in.
function noteHandoffs(now, at) {
  at = at || Date.now()
  // No worker information at all (the board can't reach the runner): this page can't
  // tell a handoff from a gap, so it relearns when the information comes back.
  if (!now) { reseedClaims = true; return [] }
  if (reseedClaims) { reseedClaims = false; rememberClaims(now, at); return [] }
  const changed = handoffJobs(claims, now, at)
  rememberClaims(now, at)
  if (changed.length) playChime()   // one chime for this poll, however many jobs moved
  return changed
}

function renderChime() {
  const b = $('chime')
  if (!b) return
  b.textContent = chimeOn ? 'Sound on' : 'Sound off'
  b.setAttribute('aria-pressed', String(chimeOn))
  b.setAttribute('aria-label', chimeOn
    ? 'Handoff sound is on. A short chime plays when a different worker takes a job over. Tap to turn it off.'
    : 'Handoff sound is off. Tap to turn it on and hear it once.')
}

// A browser lets sound start only from a tap or a key. When the sound was left on, the first one
// after a reload makes it ready; without that, a remembered "Sound on" stayed silent.
function startAudio() {
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext
    if (!audio && Ctx) audio = new Ctx()
    if (audio && audio.state === 'suspended') audio.resume()
  } catch { audio = null }
}

function toggleChime() {
  chimeOn = !chimeOn
  saveSoundState(chimeOn)
  if (chimeOn) {
    // This click is the user activation, so the context starts here, and the
    // preview is the same chime a handoff plays.
    startAudio()
    playChime()
  }
  renderChime()
}
