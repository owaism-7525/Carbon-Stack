// Movement shared by every page. The pages are complete without it.
import { EASE, count, still } from './motion.js'

const $ = (s, el = document) => el.querySelector(s)
const $$ = (s, el = document) => [...el.querySelectorAll(s)]

// Moves one glass marker from its old parent to a new one.
function glide(el, parent) {
  if (el.parentElement === parent) return
  const a = el.getBoundingClientRect()
  parent.prepend(el)
  const b = el.getBoundingClientRect()
  if (!still && b.width) el.animate([{ transform: `translate(${a.x - b.x}px, ${a.y - b.y}px) scale(${a.width / b.width}, ${a.height / b.height})` }, { transform: 'none' }], { duration: 480, easing: EASE })
}

/* green glass circle on every click */
if (!still) {
  addEventListener('pointerdown', (e) => {
    if (e.button) return
    const ring = document.createElement('span')
    ring.className = `glass-ring${e.target.closest('a, button, summary') ? ' big' : ''}`
    ring.style.left = `${e.clientX}px`
    ring.style.top = `${e.clientY}px`
    ring.addEventListener('animationend', () => ring.remove())
    document.body.append(ring)
  }, { passive: true })
}

/* navigation */
const nav = $('.nav')
const solid = () => nav.classList.toggle('solid', scrollY > 24)
solid()
addEventListener('scroll', solid, { passive: true })
const links = $('.nav-links')
const glass = $('.nav-glass')
if (glass) {
  const home = glass.parentElement
  $$('a', links).forEach((a) => a.addEventListener('mouseenter', () => glide(glass, a)))
  links.addEventListener('mouseleave', () => glide(glass, home))
}
const menu = $('#menu')
const menuBtn = $('.menu-btn')
const setMenu = (open) => {
  menu.classList.toggle('open', open)
  menuBtn.setAttribute('aria-expanded', open)
  menuBtn.textContent = open ? 'Close' : 'Menu'
  document.documentElement.classList.toggle('locked', open)
}
menuBtn.addEventListener('click', () => setMenu(!menu.classList.contains('open')))
addEventListener('keydown', (e) => { if (e.key === 'Escape' && menu.classList.contains('open')) { setMenu(false); menuBtn.focus() } })
matchMedia('(min-width: 821px)').addEventListener('change', (e) => { if (e.matches && menu.classList.contains('open')) setMenu(false) })

/* sections that rise, numbers that count, bars that grow */
const onSeen = (els, fn) => {
  const io = new IntersectionObserver((list) => list.forEach((e) => {
    if (e.isIntersecting) { io.unobserve(e.target); fn(e.target) }
  }), { rootMargin: '0px 0px -12% 0px' })
  els.forEach((el) => io.observe(el))
}
onSeen($$('.rv'), (el) => el.classList.add('in'))
$$('[data-w]').forEach((el) => { el.style.width = still ? el.dataset.w : 0 })
onSeen($$('[data-w]').map((el) => el.parentElement), (p) => { p.firstElementChild.style.width = p.firstElementChild.dataset.w })
onSeen($$('[data-count]'), (el) => count(el, Number(el.dataset.count), (v) => v.toFixed(1) + el.dataset.end))

/* background clips play only while on screen */
if (!still) {
  const io = new IntersectionObserver((list) => list.forEach((e) => (e.isIntersecting ? e.target.play().catch(() => {}) : e.target.pause())))
  $$('[data-clip]').forEach((v) => io.observe(v))
}

/* home: rolling headline and islands */
const hero = $('.hero')
if (hero) {
  const art = $$('.hero-art img')
  const scenes = $$('.scene')
  const cards = $$('.hero-cards button')
  const rolls = $$('.roll')
  let now = 0
  let timer

  const roll = (box, text) => {
    const fresh = document.createElement('span')
    fresh.textContent = text
    if (still) { box.replaceChildren(fresh); return }
    const old = box.lastElementChild
    while (box.firstElementChild !== old) box.firstElementChild.remove()
    old.style.cssText = 'position:absolute;top:0;left:0'
    old.setAttribute('aria-hidden', 'true')
    box.append(fresh)
    const opt = { duration: 800, easing: EASE, fill: 'both' }
    fresh.animate([{ transform: 'translateY(105%)' }, { transform: 'none' }], opt)
    old.animate([{ transform: 'none' }, { transform: 'translateY(-105%)' }], opt).onfinish = () => old.remove()
  }
  const show = (i, auto) => {
    clearTimeout(timer)
    $('.timer', hero)?.remove()
    if (i !== now) {
      now = i
      art.forEach((x, n) => x.classList.toggle('on', n === i))
      cards.forEach((x, n) => x.setAttribute('aria-pressed', n === i))
      scenes.forEach((x, n) => { x.hidden = n !== i })
      if (!still) scenes[i].animate([{ opacity: 0, transform: 'translateX(24px)' }, { opacity: 1, transform: 'none' }], { duration: 450, easing: EASE })
      roll(rolls[0], scenes[i].dataset.a)
      roll(rolls[1], scenes[i].dataset.b)
    }
    if (auto) {
      const t = document.createElement('i')
      t.className = 'timer'
      cards[now].append(t)
      timer = setTimeout(() => show((now + 1) % scenes.length, true), 6500)
    }
  }
  cards.forEach((c, i) => c.addEventListener('click', () => show(i, false)))
  if (!still) show(0, true)
}

/* home: the statement opens and lights up, then the island builds */
const statement = $('.statement')
if (statement) {
  const journey = $('.journey')
  const inner = $('.statement-in')
  const words = $$('p span', statement)
  const steps = $$('.journey-step > div')
  const marks = $$('.track button')
  const part = (v, a, b) => Math.min(1, Math.max(0, (v - a) / (b - a)))
  const run = () => journey.offsetHeight - innerHeight
  let step = -1

  const setStep = (n) => {
    if (n === step) return
    const first = step < 0
    step = n
    $$('.drop').forEach((g) => g.classList.toggle('on', Number(g.dataset.s) <= n))
    $$('.tag').forEach((g) => g.classList.toggle('on', Number(g.dataset.s) === n))
    steps.forEach((x, i) => { x.hidden = i !== n })
    if (!first && !still) steps[n].animate([{ opacity: 0, transform: 'translateY(26px)' }, { opacity: 1, transform: 'none' }], { duration: 380, easing: EASE })
    marks.forEach((m, i) => {
      m.classList.toggle('past', i <= n)
      if (i === n) m.setAttribute('aria-current', 'step')
      else m.removeAttribute('aria-current')
    })
  }
  const frame = () => {
    const r = statement.getBoundingClientRect()
    const p = (innerHeight - r.top) / r.height
    if (!still) {
      const k = 1 - part(p, 0.1, 0.5)
      inner.style.clipPath = `inset(${7 * k}% round ${36 * k}px)`
      words.forEach((w, i) => {
        const at = 0.48 + (i / words.length) * 0.4
        w.style.opacity = 0.28 + 0.72 * part(p, at, at + 0.08)
      })
    }
    setStep(Math.min(4, Math.max(0, Math.floor((-journey.getBoundingClientRect().top / run()) * 5))))
  }
  let queued = false
  const ask = () => {
    if (queued) return
    queued = true
    requestAnimationFrame(() => { queued = false; frame() })
  }
  frame()
  addEventListener('scroll', ask, { passive: true })
  addEventListener('resize', ask)
  marks.forEach((m, i) => m.addEventListener('click', () => {
    scrollTo({ top: journey.getBoundingClientRect().top + scrollY + run() * ((i + 0.5) / 5), behavior: still ? 'auto' : 'smooth' })
  }))
}

/* about: three ways to get your proof */
const orbs = $$('.orbs button')
const texts = $$('.route-text > div')
orbs.forEach((b, i) => b.addEventListener('click', () => {
  glide($('.orb-glass'), b)
  orbs.forEach((x) => x.setAttribute('aria-pressed', x === b))
  texts.forEach((t, n) => { t.hidden = n !== i })
  if (!still) texts[i].animate([{ opacity: 0, transform: 'translateY(20px)' }, { opacity: 1, transform: 'none' }], { duration: 350, easing: EASE })
}))
