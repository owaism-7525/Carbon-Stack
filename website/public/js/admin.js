// Admin page: reads the saved entries and shows them with readable answers.
;(() => {
const $ = (s, el = document) => el.querySelector(s)
const $$ = (s, el = document) => [...el.querySelectorAll(s)]
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`)
const when = (iso) => new Date(iso).toLocaleString([], { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' })
const kgOf = (e, k) => Number(e.kg_per_year?.[k]) || 0
let entries = []
let show = 'all'
let opened = null

const signIn = () => { $('#panel').hidden = true; $('#login').hidden = false; $('#password').focus() }

async function load() {
  const res = await fetch('/api/admin/entries').catch(() => null)
  if (res?.status === 401 || res?.status === 503) { signIn(); return }
  $('#login').hidden = true
  $('#panel').hidden = false
  if (!res?.ok) { $('#empty').hidden = false; $('#empty').textContent = 'The entries could not be loaded. Try Refresh.'; return }
  entries = (await res.json()).sort((a, b) => b.updated.localeCompare(a.updated))
  draw()
}

function answerText(q, A) {
  const v = A[q.id]
  if (q.id === 'flights') return (A.flights || []).map((f) => `${AIRPORTS[f.from]?.[0] || f.from} to ${AIRPORTS[f.to]?.[0] || f.to}, ${CABINS[f.cls] || f.cls}, ${f.ret ? 'return' : 'one way'}${f.stop ? ', with a stop' : ''}, ${f.n}× a year`).join('; ')
  if (v == null || v === '') return ''
  if (q.id === 'km') return `${v} km`
  if (q.id === 'route') return v === 'other' ? `${A.rkm} km` : ROUTES[v]?.[0] || v
  return q.opts?.find((o) => o.v === v)?.n ?? (q.id === 'elec' ? `${v} units` : v)
}

function details(e) {
  const A = e.answers || {}
  const blocks = CATEGORIES.map((cat) => {
    const rows = visible(cat, A).map((q) => [q.q, answerText(q, A)]).filter(([, a]) => a !== '')
    return rows.length ? `<div><h2>${cat.name}</h2><dl>${rows.map(([q, a]) => `<div><dt>${esc(q)}</dt><dd>${esc(a)}</dd></div>`).join('')}</dl></div>` : ''
  }).join('')
  return `<tr class="more"><td colspan="9"><div class="answers">${blocks || '<p>No answers yet.</p>'}</div><button type="button" class="remove" data-id="${esc(e.id)}">Delete this entry</button></td></tr>`
}

function draw() {
  const finished = entries.filter((e) => e.finished)
  const mean = (k) => (finished.length ? finished.reduce((s, e) => s + kgOf(e, k), 0) / finished.length : 0)
  $('#t-people').textContent = entries.length
  $('#t-done').textContent = finished.length
  $('#t-average').textContent = fmt(mean('total'))
  const top = Math.max(1, ...CATEGORIES.map((c) => mean(c.id)))
  $('#t-split').innerHTML = CATEGORIES.map((c) => `<div><span>${c.name}</span><span class="hbar"><i style="width:${(mean(c.id) / top) * 100}%"></i></span><span>${fmt(mean(c.id))}</span></div>`).join('')

  const term = $('#search').value.trim().toLowerCase()
  const list = entries.filter((e) => e.name.toLowerCase().includes(term) && (show === 'all' || e.finished === (show === 'done')))
  $('#rows').innerHTML = list.map((e) => {
    const on = e.id === opened
    return `<tr class="${on ? 'open' : ''}"><td>${esc(e.name)}</td><td><b>${fmt(kgOf(e, 'total'))}</b></td>${CATEGORIES.map((c) => `<td>${kgOf(e, c.id) ? fmt(kgOf(e, c.id)) : '–'}</td>`).join('')}<td>${e.finished ? 'Finished' : `${Number(e.sections_done) || 0} of 4`}</td><td>${esc(when(e.updated))}</td><td><button type="button" data-open="${esc(e.id)}" aria-expanded="${on}">${on ? 'Hide' : 'Answers'}</button></td></tr>${on ? details(e) : ''}`
  }).join('')
  $('.table').hidden = !list.length
  $('#empty').hidden = !!list.length
  $('#empty').textContent = entries.length ? 'No entry matches that.' : 'Nobody has used the calculator yet. Entries appear here as soon as someone answers a section.'
}

$('#rows').addEventListener('click', async (e) => {
  const open = e.target.closest('[data-open]')
  if (open) {
    const id = open.dataset.open
    opened = opened === id ? null : id
    draw()
    $(`[data-open="${id}"]`)?.focus()
  }
  const remove = e.target.closest('.remove')
  if (remove) {
    const entry = entries.find((x) => x.id === remove.dataset.id)
    if (!confirm(`Delete the entry from ${entry.name}? This cannot be undone.`)) return
    const res = await fetch(`/api/admin/entries/${entry.id}`, { method: 'DELETE' }).catch(() => null)
    if (!res?.ok && res?.status !== 404) alert('The entry could not be deleted. Please try again.')
    load()
  }
})
$('#search').addEventListener('input', draw)
$$('[data-show]').forEach((b) => b.addEventListener('click', () => {
  show = b.dataset.show
  $$('[data-show]').forEach((x) => x.setAttribute('aria-pressed', x === b))
  draw()
}))
$('#refresh').addEventListener('click', load)
$('#logout').addEventListener('click', async () => {
  await fetch('/api/admin/logout', { method: 'POST' }).catch(() => null)
  entries = []
  $('#rows').innerHTML = ''
  signIn()
})
$('#login form').addEventListener('submit', async (e) => {
  e.preventDefault()
  const wrong = $('.wrong')
  wrong.textContent = ''
  const res = await fetch('/api/admin/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password: $('#password').value }) }).catch(() => null)
  if (res?.ok) { $('#password').value = ''; load() } else wrong.textContent = (await res?.json().catch(() => null))?.error || 'Could not sign in. Please try again.'
})
if (location.protocol === 'file:') { // opened from a folder: there is no server to ask
  $('#login').hidden = false
  $('#login form').innerHTML = '<p>The admin page needs the server. Run <b>python server.py</b>, then open <b>localhost:8000/admin</b>.</p>'
} else load()
})()
