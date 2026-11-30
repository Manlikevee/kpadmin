/* Homepage campus gallery strip (Tunmise, 30 Nov 2026).
   Self-contained: does not touch site.js or the page's own scripts. */
(function () {
  'use strict';
  var reduce = window.matchMedia('(prefers-reduced-motion: reduce)');

  /* Campus switcher: one campus at a time, up to five photos each */
  var tabs = Array.prototype.slice.call(document.querySelectorAll('[data-campus-tab]'));
  var panels = Array.prototype.slice.call(document.querySelectorAll('[data-campus-panel]'));
  tabs.forEach(function (tab) {
    tab.addEventListener('click', function () {
      var id = tab.getAttribute('data-campus-tab');
      tabs.forEach(function (t) { t.setAttribute('aria-pressed', t === tab ? 'true' : 'false'); });
      panels.forEach(function (p) {
        var on = p.getAttribute('data-campus-panel') === id;
        p.hidden = !on;
        p.classList.remove('is-swap');
        if (on && !reduce.matches) { void p.offsetWidth; p.classList.add('is-swap'); }
      });
    });
  });
})();
