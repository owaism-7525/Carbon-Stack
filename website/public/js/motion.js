export const still = matchMedia('(prefers-reduced-motion: reduce)').matches
export const EASE = 'cubic-bezier(.22, 1, .36, 1)'

// Number that glides from what it shows now to its new value.
export function count(el, to, format) {
  const from = el._v || 0
  el._v = to
  cancelAnimationFrame(el._f)
  if (still || document.hidden || from === to) { el.textContent = format(to); return }
  const t0 = performance.now()
  const step = (t) => {
    const p = Math.min(1, Math.max(0, (t - t0) / 900))
    el.textContent = format(from + (to - from) * (1 - (1 - p) ** 4))
    if (p < 1) el._f = requestAnimationFrame(step)
  }
  el._f = requestAnimationFrame(step)
}
