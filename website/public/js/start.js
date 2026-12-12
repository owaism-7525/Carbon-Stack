// Runs before the page is drawn: marks scripts as available, and shows the
// loading screen on the first visit and on reload, not on every page.
(function () {
  var root = document.documentElement
  root.classList.add('js')
  try {
    var nav = performance.getEntriesByType('navigation')[0]
    if (sessionStorage.getItem('cs-seen') && !(nav && nav.type === 'reload')) root.classList.add('seen')
    sessionStorage.setItem('cs-seen', '1')
  } catch (e) { /* storage blocked */ }
})()
