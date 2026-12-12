// The calculator: question cards, results, commute comparison, and saving.
import { AIRPORTS, AVERAGE, AVERAGE_TOTAL, BUDGET, CABINS, COMMUTE, PK_AIRPORTS, ROUTES, calc, commuteRow, flightDistance, flightKg, fmt, levers } from './footprint.js'
import { CATEGORIES, answered, isDone, visible } from './questions.js'
import { EASE, count, still } from './motion.js'

const $ = (s, el = document) => el.querySelector(s)
const $$ = (s, el = document) => [...el.querySelectorAll(s)]
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`)
const KEY = 'carbonstack-calculator'
const EMPTY = { scope: 'full', flights: [] }

/* ---------- state, kept in this browser and in the server's JSON file ---------- */
let state = { name: '', id: null, answers: { ...EMPTY } }
try {
  const s = JSON.parse(localStorage.getItem(KEY))
  if (s?.answers) state = { name: String(s.name || ''), id: s.id || null, answers: { ...EMPTY, ...s.answers } }
} catch { /* nothing saved yet */ }

const keep = () => { try { localStorage.setItem(KEY, JSON.stringify(state)) } catch { /* private mode */ } }
const done = () => CATEGORIES.filter((c) => isDone(c, state.answers))

const saved = $('#saved')
let saveTimer
let saving = false
let again = false
async function save() {
  clearTimeout(saveTimer)
  if (!state.name) return
  if (saving) { again = true; return }
  saving = true
  const mine = state
  const c = calc(mine.answers)
  const round = (v) => Math.round(v * 10) / 10
  try {
    const send = () => fetch('/api/entries', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        id: mine.id,
        name: mine.name,
        sections_done: done().length,
        kg_per_year: { total: round(c.total), travel: round(c.travel), home: round(c.home), food: round(c.food), shopping: round(c.shopping) },
        answers: mine.answers,
      }),
    })
    let res = await send()
    if (res.status === 404 && mine.id) { mine.id = null; res = await send() } // removed by the admin
    if (!res.ok) throw new Error(res.status)
    mine.id = (await res.json()).id
    if (mine === state) keep()
    saved.textContent = `Saved for ${mine.name}`
  } catch {
    saved.textContent = 'Could not save your answers. We will try again after your next change.'
  }
  saved.hidden = mine !== state
  saving = false
  if (again) { again = false; save() }
}
const set = (patch) => {
  state.answers = { ...state.answers, ...patch }
  keep()
  clearTimeout(saveTimer)
  saveTimer = setTimeout(save, 900)
}

/* ---------- cards and result ---------- */
let pick = null
function draw() {
  const A = state.answers
  const c = calc(A)
  const finished = done()
  const complete = finished.length === CATEGORIES.length

  CATEGORIES.forEach((cat) => {
    const card = $(`.deck-card[data-cat=${cat.id}]`)
    const ok = finished.includes(cat)
    const list = visible(cat, A)
    const n = list.filter((q) => answered(q, A)).length
    card.classList.toggle('done', ok)
    $('.deck-line', card).textContent = ok ? `${fmt(c[cat.id])} a year` : n ? `${n} of ${list.length} answered` : cat.line
    $('.deck-go', card).textContent = ok ? 'Edit' : n ? 'Continue' : 'Start'
  })
  $('#tally').textContent = complete ? 'All four done. Your result is below.' : `${finished.length} of 4 sections done`
  $('.tally-bar i').style.width = `${finished.length * 25}%`
  $('#so-far').hidden = complete
  count($('#so-far b'), c.total, fmt)

  const tips = levers(A).slice(0, 6)
  $('#tips').hidden = !tips.length
  $('.levers').innerHTML = tips.map((t) => `<button type="button" aria-pressed="false"><b>−${fmt(t.saved)}</b><span>${esc(t.text)}</span></button>`).join('')
  $$('.levers button').forEach((b, i) => b.addEventListener('click', () => {
    pick = pick?.text === tips[i].text ? null : tips[i]
    drawTotals()
  }))
  if (!tips.some((t) => t.text === pick?.text)) pick = null
  $('#result').hidden = !complete
  if (complete) requestAnimationFrame(drawTotals)
}

function drawTotals() {
  const A = state.answers
  const c = calc(A)
  const total = c.total - (pick?.saved || 0)
  $('#r-title').textContent = pick ? 'Your year with that change' : state.name ? `${state.name}, your year weighs` : 'Your year weighs'
  count($('#r-total'), total, fmt)
  $('#r-range').textContent = pick ? `of CO₂e. That is ${fmt(pick.saved)} less.` : `of CO₂e. Likely between ${fmt(c.lo)} and ${fmt(c.hi)}.`
  $$('[data-scope]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.scope === A.scope))
  const top = Math.max(c.total, BUDGET)
  const peers = [total, AVERAGE_TOTAL, BUDGET]
  $$('.peers > div').forEach((el, i) => {
    $('b', el).textContent = fmt(peers[i])
    $('i', el).style.width = `${(peers[i] / top) * 100}%`
  })
  const max = Math.max(...CATEGORIES.flatMap((x) => [c[x.id], AVERAGE[x.id]]))
  CATEGORIES.forEach((x) => {
    const el = $(`.result-cats [data-cat=${x.id}]`)
    const kg = c[x.id] - (pick?.cat === x.id ? pick.saved : 0)
    $('.num', el).textContent = fmt(kg)
    $('i', el).style.width = `${(kg / max) * 100}%`
    $('em', el).style.left = `${(AVERAGE[x.id] / max) * 100}%`
    $('small', el).textContent = `Average in Pakistan ${fmt(AVERAGE[x.id])}`
  })
  $$('.levers button').forEach((b) => b.setAttribute('aria-pressed', $('span', b).textContent === pick?.text))
  const credits = Math.ceil(total / 1000)
  $('#r-credits').textContent = `${credits} ${credits === 1 ? 'credit' : 'credits'}`
}

$$('[data-scope]').forEach((b) => b.addEventListener('click', () => { set({ scope: b.dataset.scope }); draw() }))
$('#again').addEventListener('click', () => {
  clearTimeout(saveTimer)
  state = { name: '', id: null, answers: { ...EMPTY } }
  pick = null
  keep()
  saved.hidden = true
  draw()
  scrollTo({ top: 0, behavior: still ? 'auto' : 'smooth' })
  $('.deck-card').focus({ preventScroll: true })
})

/* ---------- distance control: a dotted track with a glass marker ---------- */
const trackHtml = (label, max = 60) => `<div class="dots"><div class="dots-row" aria-hidden="true"></div><span class="dots-knob" aria-hidden="true"></span><input type="range" min="1" max="${max}" aria-label="${label}"></div>`
function track(el, value, onChange) {
  const input = $('input', el)
  const row = $('.dots-row', el)
  row.innerHTML = '<i></i>'.repeat(40)
  const paint = (v) => {
    const at = Math.min(Number(input.max), Math.max(1, Number(v) || 1))
    const k = (at - 1) / (input.max - 1)
    input.value = at
    input.setAttribute('aria-valuetext', `${at} km`)
    el.style.setProperty('--k', k)
    ;[...row.children].forEach((d, i) => d.classList.toggle('on', i / 39 <= k))
  }
  input.addEventListener('input', () => { paint(input.value); onChange(Number(input.value)) })
  paint(value)
  return paint
}

/* ---------- question sheet ---------- */
const sheet = $('#sheet')
const box = $('.question', sheet)
const page = $('#page')
const NAME = { id: 'name', type: 'name', q: 'First, what is your name?', hint: 'We use it to put your result together.', why: 'Your name and answers are saved by CarbonStack so our team can review the results.' }
let cat
let q
let origin
let askName = false
let stepping = null
let closing = false

const list = () => (askName ? [NAME, ...visible(cat, state.answers)] : visible(cat, state.answers))
const ok = () => (q.type === 'name' ? !!state.name.trim() : answered(q, state.answers))

function foot() {
  const l = list()
  const at = l.findIndex((x) => x.id === q.id)
  $('.pips', sheet).innerHTML = l.map((x, i) => `<i class="${i < at ? 'past' : i === at ? 'now' : ''}"></i>`).join('')
  $('.pips', sheet).setAttribute('aria-label', `Question ${at + 1} of ${l.length}`)
  $('[data-do=back]', sheet).disabled = at === 0
  $('[data-do=next]', sheet).disabled = !ok()
  $('[data-do=next]', sheet).textContent = at === l.length - 1 ? 'Finish' : 'Next'
  $('.sheet-foot span', sheet).textContent = `${cat.name} so far`
  count($('.sheet-foot .num', sheet), calc(state.answers)[cat.id], fmt)
}

const optionsHtml = () => `<div class="opts${q.opts.length > 6 ? ' many' : ''}">${q.opts.map((x, i) => `<button type="button" style="--n:${i}" data-i="${i}" aria-pressed="${state.answers[q.id] === x.v}"><b>${esc(x.n)}</b>${x.s ? `<small>${esc(x.s)}</small>` : ''}</button>`).join('')}</div>`

function drawQuestion(dir) {
  const A = state.answers
  if (q.id === 'km' && A.km == null) set({ km: 10 }) // so the marker has somewhere to sit
  let body = ''
  if (q.type === 'name') body = `<input class="name-in" type="text" maxlength="60" autocomplete="name" placeholder="Your name" aria-label="Your name" value="${esc(state.name)}">`
  if (q.type === 'km') body = `<div class="km"><div class="km-num"><input type="number" min="1" max="500" inputmode="decimal" aria-label="One-way distance in km" value="${esc(state.answers.km)}"><span>km</span></div>${trackHtml('One-way distance in km')}</div>`
  if (q.opts) body = optionsHtml()
  if (q.type === 'elec') body += `<label class="field">Or type your average units<input type="number" min="1" inputmode="numeric" value="${esc(A.elec)}"></label>`
  if (q.type === 'route' || q.type === 'flights') body = '<div class="custom"></div>'
  box.innerHTML = `<h2 tabindex="-1">${esc(q.q)}</h2>${q.hint ? `<p class="hint">${esc(q.hint)}</p>` : ''}${body}${q.why ? `<p class="why">${esc(q.why)}</p>` : ''}`

  if (q.type === 'name') {
    const input = $('.name-in', box)
    input.addEventListener('input', () => { state.name = input.value.trimStart(); keep(); foot() })
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && ok()) step(1) })
  }
  if (q.type === 'km') {
    const input = $('.km-num input', box)
    const paint = track($('.dots', box), state.answers.km, (km) => { input.value = km; set({ km }); foot() })
    input.addEventListener('input', () => { set({ km: input.value }); paint(input.value); foot() })
  }
  if (q.type === 'elec') {
    $('.field input', box).addEventListener('input', (e) => {
      set({ elec: e.target.value === '' ? null : Number(e.target.value) })
      $$('.opts button', box).forEach((b) => b.setAttribute('aria-pressed', q.opts[b.dataset.i].v === state.answers.elec))
      foot()
    })
  }
  if (q.opts) {
    $$('.opts button', box).forEach((b) => b.addEventListener('click', () => {
      if (stepping) return // one tap, one step
      set({ [q.id]: q.opts[b.dataset.i].v })
      $$('.opts button', box).forEach((x) => x.setAttribute('aria-pressed', x === b))
      foot()
      stepping = setTimeout(() => { stepping = null; step(1) }, 320)
    }))
  }
  if (q.type === 'route') drawRoute()
  if (q.type === 'flights') drawFlights()

  $('.sheet-body', sheet).scrollTop = 0
  foot()
  ;($('.name-in', box) || $('h2', box)).focus({ preventScroll: true })
  if (dir && !still) box.animate([{ opacity: 0, transform: `translateX(${dir * 70}px)` }, { opacity: 1, transform: 'none' }], { duration: 400, easing: EASE })
}

function drawRoute() {
  const A = state.answers
  const el = $('.custom', box)
  el.innerHTML = `<div class="opts many">${Object.entries(ROUTES).map(([k, [n, km]], i) => `<button type="button" style="--n:${i}" data-k="${k}" aria-pressed="${A.route === k}"><b>${n}</b>${km ? `<small>${km} km</small>` : ''}</button>`).join('')}</div>
    <label class="field"${A.route === 'other' ? '' : ' hidden'}>One-way distance in km<input type="number" min="1" inputmode="decimal" value="${esc(A.rkm)}"></label>`
  $$('button', el).forEach((b) => b.addEventListener('click', () => {
    set({ route: b.dataset.k })
    $$('button', el).forEach((x) => x.setAttribute('aria-pressed', x === b))
    $('.field', el).hidden = b.dataset.k !== 'other'
    foot()
  }))
  $('input', el).addEventListener('input', (e) => { set({ rkm: e.target.value }); foot() })
}

const draft = { from: 'LHE', to: 'DXB', cls: 'eco', ret: true, stop: false, low: false, n: 1 }
function drawFlights() {
  const el = $('.custom', box)
  el.className = 'custom flights'
  const abroad = Object.keys(AIRPORTS).filter((k) => !PK_AIRPORTS.includes(k))
  const options = (sel) => [['Pakistan', PK_AIRPORTS], ['Abroad', abroad]].map(([g, keys]) => `<optgroup label="${g}">${keys.map((k) => `<option value="${k}"${k === sel ? ' selected' : ''}>${AIRPORTS[k][0]}</option>`).join('')}</optgroup>`).join('')
  const sw = (k, off, yes) => `<div class="seg" role="group"><button type="button" data-k="${k}" data-v="" aria-pressed="${!draft[k]}">${off}</button><button type="button" data-k="${k}" data-v="1" aria-pressed="${draft[k]}">${yes}</button></div>`
  el.innerHTML = `<div class="flight-list"></div>
    <div class="flight-form">
      <label>From<select data-k="from">${options(draft.from)}</select></label>
      <label>To<select data-k="to">${options(draft.to)}</select></label>
      <label>Cabin<select data-k="cls">${Object.entries(CABINS).map(([k, n]) => `<option value="${k}"${k === draft.cls ? ' selected' : ''}>${n}</option>`).join('')}</select></label>
      <label>Times a year<input data-k="n" type="number" min="1" max="99" inputmode="numeric" value="${draft.n}"></label>
    </div>
    <div class="flight-sw">${sw('ret', 'One way', 'Return')}${sw('stop', 'Direct', 'With a stop')}${sw('low', 'Full-service airline', 'Low-cost airline')}</div>
    <div class="flight-add"><button type="button" class="btn deep">Add this flight</button><span></span></div>`
  const quote = () => {
    const same = draft.from === draft.to
    $('.flight-add .btn', el).disabled = same || !(Number(draft.n) > 0)
    $('.flight-add span', el).textContent = same ? 'Choose two different airports.' : `${Math.round(flightDistance(draft.from, draft.to)).toLocaleString()} km each way, ${fmt(flightKg(state.answers, draft))} a year`
  }
  const drawList = () => {
    $('.flight-list', el).innerHTML = state.answers.flights.map((f) => `<div class="flight"><span><b>${esc(AIRPORTS[f.from]?.[0])} to ${esc(AIRPORTS[f.to]?.[0])}</b>${f.ret ? ', return' : ', one way'}, ${esc(f.n)}× a year</span><b>${fmt(flightKg(state.answers, f))}</b><button type="button">Remove</button></div>`).join('')
    $$('.flight-list button', el).forEach((b, i) => b.addEventListener('click', () => {
      set({ flights: state.answers.flights.filter((_, n) => n !== i) })
      drawList()
      foot()
      $('select', el).focus()
    }))
  }
  $$('.flight-form [data-k]', el).forEach((f) => f.addEventListener('input', () => { draft[f.dataset.k] = f.value; quote() }))
  $$('.flight-sw button', el).forEach((b) => b.addEventListener('click', () => {
    draft[b.dataset.k] = !!b.dataset.v
    $$('button', b.parentElement).forEach((x) => x.setAttribute('aria-pressed', x === b))
    quote()
  }))
  $('.flight-add .btn', el).addEventListener('click', () => {
    set({ flights: [...state.answers.flights, { ...draft, n: Number(draft.n) }] })
    drawList()
    foot()
  })
  quote()
  drawList()
}

function step(d) {
  const l = list()
  const n = l.findIndex((x) => x.id === q.id) + d
  if (n < 0) return
  if (q.type === 'name') { state.name = state.name.trim(); keep() }
  if (n >= l.length) { close(true); return }
  q = l[n]
  drawQuestion(d)
}

function open(next, e) {
  if (!sheet.hidden) return
  cat = next
  const b = e.currentTarget.getBoundingClientRect()
  origin = `${e.clientX || b.left + b.width / 2}px ${e.clientY || b.top + b.height / 2}px`
  askName = !state.name.trim()
  const l = list()
  q = askName ? NAME : l.find((x) => !answered(x, state.answers)) || l[0]
  $('.sheet-top b', sheet).textContent = cat.name
  sheet.setAttribute('aria-label', `${cat.name} questions`)
  $('.sheet-art', sheet).src = cat.image
  sheet.hidden = false
  page.inert = true
  document.documentElement.classList.add('locked')
  drawQuestion(0)
  const size = Math.ceil(Math.hypot(innerWidth, innerHeight))
  if (!still) sheet.animate([{ clipPath: `circle(0px at ${origin})` }, { clipPath: `circle(${size}px at ${origin})` }], { duration: 750, easing: EASE })
}

async function close(finished) {
  if (sheet.hidden || closing) return
  closing = true
  sheet.inert = true
  clearTimeout(stepping)
  stepping = null
  state.name = state.name.trim()
  keep()
  if (Object.keys(state.answers).length > 2 || finished) save()
  draw()
  if (!still) {
    const size = Math.ceil(Math.hypot(innerWidth, innerHeight))
    const fold = sheet.animate([{ clipPath: `circle(${size}px at ${origin})` }, { clipPath: `circle(0px at ${origin})` }], { duration: 650, easing: EASE, fill: 'forwards' })
    await Promise.race([fold.finished, new Promise((r) => setTimeout(r, 900))])
    sheet.hidden = true
    fold.cancel()
  }
  sheet.hidden = true
  page.inert = false
  closing = false
  sheet.inert = false
  document.documentElement.classList.remove('locked')
  const result = $('#result')
  if (finished && !result.hidden) {
    scrollTo({ top: result.getBoundingClientRect().top + scrollY - 90, behavior: still ? 'auto' : 'smooth' })
    result.focus({ preventScroll: true })
  } else $(`.deck-card[data-cat=${cat.id}]`).focus({ preventScroll: true })
}

CATEGORIES.forEach((c) => $(`.deck-card[data-cat=${c.id}]`).addEventListener('click', (e) => open(c, e)))
$('[data-do=close]', sheet).addEventListener('click', () => close(false))
$('[data-do=back]', sheet).addEventListener('click', () => { if (!stepping) step(-1) })
$('[data-do=next]', sheet).addEventListener('click', () => { if (!stepping && ok()) step(1) })
addEventListener('keydown', (e) => { if (e.key === 'Escape' && !sheet.hidden) close(false) })

/* ---------- commute comparison ---------- */
const kg = (v) => `${Math.round(v).toLocaleString()} kg`
let mine = 'cd70'
let km = 12
let days = 6
const modes = $('.modes')
const order = [...COMMUTE].sort((a, b) => commuteRow(a, 1, 1).perKm - commuteRow(b, 1, 1).perKm)
modes.innerHTML = order.map((m) => `<button type="button" data-m="${m.id}"><span>${m.n}</span><span class="hbar"><i></i></span><span class="mode-kg"><b></b><small></small></span></button>`).join('')
function drawCommute() {
  const rows = order.map((m) => commuteRow(m, km, days))
  const me = rows.find((r) => r.id === mine)
  const max = Math.max(...rows.map((r) => r.perKm))
  $('#c-km').textContent = `${km} km`
  $('#c-days').innerHTML = `<b>${days}</b> ${days === 1 ? 'day' : 'days'} a week`
  $$('.days button').forEach((b, i) => b.setAttribute('aria-pressed', i + 1 === days))
  const [name, cost, sum] = $$('.commute-me p')
  name.textContent = me.n
  $('.commute-me > b').textContent = kg(me.year)
  cost.textContent = `a year${me.rupees ? `, about Rs ${(Math.round(me.rupees / 10) * 10).toLocaleString()} a month in ${me.e === 'elec' ? 'charging' : 'fuel'}` : ''}`
  sum.textContent = `${(km * 2 * days * 52).toLocaleString()} km a year × ${me.perKm < 10 && me.perKm > 0 ? me.perKm.toFixed(1) : Math.round(me.perKm)} g per km`
  $$('button', modes).forEach((b, i) => {
    const diff = rows[i].year - me.year
    b.setAttribute('aria-pressed', rows[i].id === mine)
    $('i', b).style.width = `${(rows[i].perKm / max) * 100}%`
    $('b', b).textContent = kg(rows[i].year)
    const s = $('small', b)
    s.className = diff < -0.5 ? 'less' : ''
    s.textContent = rows[i].id === mine ? 'your trip' : Math.abs(diff) < 0.5 ? 'the same' : `${kg(Math.abs(diff))} ${diff > 0 ? 'more' : 'less'}`
  })
}
track($('#c-track'), km, (v) => { km = v; drawCommute() })
$$('.days button').forEach((b, i) => b.addEventListener('click', () => { days = i + 1; drawCommute() }))
$$('button', modes).forEach((b) => b.addEventListener('click', () => { mine = b.dataset.m; drawCommute() }))

draw()
drawCommute()
