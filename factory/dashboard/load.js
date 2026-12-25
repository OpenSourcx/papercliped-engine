// Reading the projects and their jobs.

async function loadProjects() {
  let res
  try { res = await fetch('projects.json', { cache: 'no-store' }) } catch { return null }
  if (!res.ok) return null
  try {
    const data = await res.json()
    viewer = data.viewer || null
    dashboardZone = validZone(data.time_zone) || browserZone
    return data.projects
  } catch { return null }
}

// factory/bin/job writes each jobs/<id>/job.json.
async function loadProjectJobs(base, project) {
  let listing
  try { listing = await fetchText(`${base}jobs/`) } catch { return [] }
  const doc = new DOMParser().parseFromString(listing, 'text/html')
  const ids = [...doc.querySelectorAll('a')]
    .map((a) => decodeURIComponent(a.getAttribute('href')))
    .filter((h) => h.endsWith('/'))
    .map((h) => h.slice(0, -1))
    .sort()
  const jobs = await Promise.all(ids.map(async (id) => {
    let job = null
    let saved = null
    try { saved = await fetchText(`${base}jobs/${id}/job.json`) } catch { return null } // no job in this folder
    try { job = { ...JSON.parse(saved), id } } catch { return { id, damaged: `${id}: job.json is damaged: the file isn't valid JSON` } }
    // factory/bin/progress writes checklist.json next to it: the spec's steps and
    // what the build has really done with them. Read-only here, like every job file.
    // The coordinator's own record first, when the board can serve it: the copy in
    // the job folder is a mirror that anything able to write the repository can
    // write. Falling back to that file is honest about it -- the states show as
    // not being recorded, whatever the file says about itself.
    job.checklist = null
    try {
      job.checklist = await api(`api/progress?project=${encodeURIComponent(project || '')}&job=${encodeURIComponent(id)}`)
    } catch {
      try {
        const mirror = JSON.parse(await fetchText(`${base}jobs/${id}/checklist.json`))
        job.checklist = { ...mirror, authority: 'mirror', read_only: true }
      } catch { job.checklist = null }
    }
    return job
  }))
  return jobs.filter(Boolean).map((j) => ({
    ...j, project, base, key: project ? `${project}/${j.id}` : j.id,
  }))
}

async function loadJobs() {
  loadProblems = []
  if (projects === null) return loadProjectJobs('', null)
  const lists = await Promise.all(projects.map(async (p) => {
    try { return await loadProjectJobs(p.base, p.name) } catch (err) {
      loadProblems.push(`${p.name}: ${err.message}`)
      return []
    }
  }))
  // Oldest first, so each column shows the newest on top.
  return lists.flat().sort((a, b) => String(a.started || '').localeCompare(String(b.started || '')))
}
