(function () {
  var root = document.documentElement;
  var ICONS = {
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M19 5l-1.5 1.5M6.5 17.5L5 19"/>',
    moon: '<path d="M20 14.5A8 8 0 019.5 4 8 8 0 1020 14.5z"/>',
    menu: '<path d="M4 7h16M4 12h16M4 17h16"/>', x: '<path d="M6 6l12 12M18 6L6 18"/>',
    check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>', left: '<path d="M15 5l-7 7 7 7"/>', right: '<path d="M9 5l7 7-7 7"/>'
  };
  function ic(n) { return '<svg class="i" viewBox="0 0 24 24">' + ICONS[n] + '</svg>' }

  /* ---------- theme (key shared with the admin portal) ---------- */
  function isDark() { var t = root.getAttribute('data-theme'); return t ? t === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches }
  var tb = document.getElementById('theme');
  function paint() { if (!tb) return; tb.innerHTML = ic(isDark() ? 'sun' : 'moon'); tb.setAttribute('aria-label', isDark() ? 'Switch to light mode' : 'Switch to dark mode') }
  if (tb) tb.onclick = function () { var n = isDark() ? 'light' : 'dark'; root.setAttribute('data-theme', n); try { localStorage.setItem('kp-theme', n) } catch (e) { } paint() };
  paint();

  /* ---------- mobile menu ---------- */
  var bg = document.getElementById('burger'), dr = document.getElementById('drawer');
  if (bg && dr) {
    bg.innerHTML = ic('menu');
    bg.onclick = function () { var o = dr.classList.toggle('open'); bg.innerHTML = ic(o ? 'x' : 'menu'); bg.setAttribute('aria-expanded', o); document.body.style.overflow = o ? 'hidden' : '' };
  }

  /* ---------- toast ---------- */
  function toast(m) { var t = document.createElement('div'); t.className = 'toast'; t.setAttribute('role', 'status'); t.innerHTML = ic('check') + '<span></span>'; t.querySelector('span').textContent = m; document.body.appendChild(t); setTimeout(function () { t.remove() }, 3200) }

  /* ---------- demo forms ---------- */
  document.querySelectorAll('form[data-demo]').forEach(function (f) {
    f.addEventListener('submit', function (e) { e.preventDefault(); toast(f.dataset.demo); f.reset(); var a = f.querySelector('.amt'); if (a && window.kpGiveReset) window.kpGiveReset() });
  });

  /* ---------- year ---------- */
  document.querySelectorAll('[data-year]').forEach(function (y) { y.textContent = new Date().getFullYear() });

/* ---------- countdown through confirmed database events ---------- */
var cd = document.getElementById('cd');

if (cd) {
  var label = document.getElementById('cdDate');
  var data = document.getElementById('countdown-events');
  var timezoneData = document.getElementById('site-time-zone');
  var siteTimezone = timezoneData ? JSON.parse(timezoneData.textContent) : Intl.DateTimeFormat().resolvedOptions().timeZone;
  var events = data ? JSON.parse(data.textContent).map(function (event) {
    return { title: event.title, start: new Date(event.start_at) };
  }).filter(function (event) { return !isNaN(event.start.getTime()); }).sort(function (a, b) { return a.start - b.start; }) : [];
  var target = null;
  var formatEventTime = function (date) {
    var dateParts = new Intl.DateTimeFormat('en-GB', {
      weekday: 'short', day: 'numeric', month: 'short', timeZone: siteTimezone
    }).formatToParts(date);
    var time = new Intl.DateTimeFormat('en-GB', {
      hour: 'numeric', minute: '2-digit', hour12: true, timeZone: siteTimezone
    }).format(date).replace(/\s/g, '').toLowerCase();
    var part = function (name) { return dateParts.find(function (item) { return item.type === name; }).value; };
    return part('weekday') + ' ' + part('day') + ' ' + part('month') + '. ' + time;
  };
  var chooseNext = function () {
    target = events.find(function (event) { return event.start > new Date(); }) || null;
    if (target && label) label.textContent = target.title + ' · ' + formatEventTime(target.start);
    if (!target) { cd.hidden = true; if (label) label.textContent = 'No upcoming events scheduled'; }
  };
  chooseNext();
  if (!target || isNaN(target.start.getTime())) { cd.hidden = true; return; }

  var tick = function () {
    if (!target || target.start <= new Date()) chooseNext();
    if (!target) return;
    var s = Math.max(0, Math.floor((target.start - new Date()) / 1000));

    var v = [
      Math.floor(s / 86400),
      Math.floor(s % 86400 / 3600),
      Math.floor(s % 3600 / 60),
      s % 60
    ];

    cd.querySelectorAll('strong').forEach(function (el, i) {
      el.textContent = String(v[i]).padStart(2, '0');
    });
  };

  tick();
  setInterval(tick, 1000);
}

  /* ---------- filters + search: .fchip[data-f] and items [data-c] inside [data-list] ---------- */
  document.querySelectorAll('[data-filters]').forEach(function (grp) {
    var list = document.querySelector(grp.dataset.filters), q = grp.querySelector('input'), cur = 'all';
    var empty = list.parentNode.querySelector('.empty');
    function run() {
      var term = q ? q.value.toLowerCase().trim() : '', n = 0;
      list.querySelectorAll('[data-c]').forEach(function (it) {
        var ok = (cur === 'all' || it.dataset.c.split(' ').indexOf(cur) > -1) && (!term || it.textContent.toLowerCase().indexOf(term) > -1);
        it.hidden = !ok; if (ok) n++;
      });
      if (empty) empty.hidden = n > 0;
    }
    grp.addEventListener('click', function (e) { var b = e.target.closest('.fchip'); if (!b) return; grp.querySelectorAll('.fchip').forEach(function (x) { x.classList.toggle('on', x === b) }); cur = b.dataset.f; run() });
    if (q) q.addEventListener('input', run);
  });

  /* ---------- gallery: client-side filters + scroll-to-reveal ---------- */
  var gal = document.getElementById('gal');
  if (gal) {
    var GALLERY_STEP = 12;
    var cards = [].slice.call(gal.querySelectorAll('.gi'));
    var chips = [].slice.call(document.querySelectorAll('#galleryFilters .fchip'));
    var branchSelect = document.getElementById('galleryBranch');
    var searchField = document.getElementById('gallerySearch');
    var moreButton = document.getElementById('galleryMore');
    var emptyBox = document.getElementById('galleryEmpty');
    var emptyTitle = document.getElementById('galleryEmptyTitle');
    var countLabel = document.getElementById('galleryCount');
    var activeCategory = 'all';
    var filtered = [];
    var shown = 0;
    var params = new URLSearchParams(window.location.search);

    var wantedCampus = params.get('campus') || params.get('branch');
    chips.forEach(function (chip) { if (chip.dataset.f === wantedCampus) activeCategory = chip.dataset.f });
    // The chips are campuses. A campus with no photos of its own shows the general (untagged) photos.
    var campusHasPhotos = function (id) { return cards.some(function (card) { return card.dataset.branch === id }) };
    // "All" mixes the campuses in a fresh random order on each visit; a campus tab keeps newest first.
    var shuffled = cards.slice();
    for (var shuffleAt = shuffled.length - 1; shuffleAt > 0; shuffleAt--) {
      var shufflePick = Math.floor(Math.random() * (shuffleAt + 1)), shuffleHeld = shuffled[shuffleAt];
      shuffled[shuffleAt] = shuffled[shufflePick]; shuffled[shufflePick] = shuffleHeld;
    }
    if (branchSelect && params.get('branch')) branchSelect.value = params.get('branch');
    if (searchField && params.get('q')) searchField.value = params.get('q');

    var galleryPlural = function (n) { return n === 1 ? 'photo' : 'photos' };
    var matches = function (card) {
      if (activeCategory !== 'all' && card.dataset.branch !== (campusHasPhotos(activeCategory) ? activeCategory : '')) return false;
      if (branchSelect && branchSelect.value && card.dataset.branch !== branchSelect.value) return false;
      var term = searchField ? searchField.value.trim().toLowerCase() : '';
      if (!term) return true;
      return (card.dataset.t || '').toLowerCase().indexOf(term) > -1 || (card.dataset.d || '').toLowerCase().indexOf(term) > -1;
    };
    var updateCount = function () {
      if (!countLabel) return;
      if (!filtered.length) countLabel.textContent = 'No photos to show';
      else if (shown >= filtered.length) countLabel.textContent = filtered.length + ' ' + galleryPlural(filtered.length);
      else countLabel.textContent = 'Showing ' + shown + ' of ' + filtered.length + ' ' + galleryPlural(filtered.length);
    };
    var syncUrl = function () {
      if (!window.history || !history.replaceState) return;
      var next = new URLSearchParams();
      if (activeCategory !== 'all') next.set('campus', activeCategory);
      if (branchSelect && branchSelect.value) next.set('branch', branchSelect.value);
      if (searchField && searchField.value.trim()) next.set('q', searchField.value.trim());
      var qs = next.toString();
      try { history.replaceState(null, '', window.location.pathname + (qs ? '?' + qs : '')) } catch (e) { }
    };
    var revealMore = function (count) {
      var end = Math.min(shown + count, filtered.length);
      for (var i = shown; i < end; i++) filtered[i].hidden = false;
      shown = end;
      if (moreButton) moreButton.hidden = !filtered.length || shown >= filtered.length;
      updateCount();
    };
    var refreshGallery = function () {
      var ordered = activeCategory === 'all' ? shuffled : cards;
      ordered.forEach(function (card) { gal.appendChild(card) });
      gal.classList.toggle('gallery-one-campus', activeCategory !== 'all');
      filtered = ordered.filter(matches);
      cards.forEach(function (card) { card.hidden = true });
      shown = 0;
      chips.forEach(function (chip) {
        var on = chip.dataset.f === activeCategory;
        chip.classList.toggle('on', on);
        chip.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
      if (emptyBox) emptyBox.hidden = filtered.length > 0;
      if (emptyTitle) emptyTitle.textContent = cards.length ? 'No photos match these filters' : 'No photos here yet';
      revealMore(GALLERY_STEP);
      syncUrl();
    };

    chips.forEach(function (chip) {
      chip.addEventListener('click', function () { activeCategory = chip.dataset.f; refreshGallery() });
    });
    if (branchSelect) branchSelect.addEventListener("change", refreshGallery);
    if (searchField) {
      var searchTimer;
      searchField.addEventListener('input', function () { clearTimeout(searchTimer); searchTimer = setTimeout(refreshGallery, 160) });
    }
    if (moreButton) moreButton.addEventListener('click', function () { revealMore(GALLERY_STEP) });
    if ('IntersectionObserver' in window && moreButton && moreButton.parentNode) {
      var sentinel = document.createElement('div');
      sentinel.className = 'gallery-sentinel';
      sentinel.setAttribute('aria-hidden', 'true');
      moreButton.parentNode.insertBefore(sentinel, moreButton);
      new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) { if (entry.isIntersecting) revealMore(GALLERY_STEP) });
      }, { rootMargin: '500px 0px' }).observe(sentinel);
    }
    refreshGallery();
  }

  /* ---------- gallery lightbox ---------- */
  var gal = document.getElementById('gal');
  if (gal) {
    var lb = null, idx = 0;
    var vis = function () { return [].slice.call(gal.querySelectorAll('.gi')).filter(function (g) { return !g.hidden }) };
    var show = function () {
      var items = vis(), g = items[(idx + items.length) % items.length]; idx = items.indexOf(g);
      var photo = g.querySelector('img').cloneNode();
      photo.alt = g.dataset.d || 'Gallery photo';
      var fig = lb.querySelector('figure'); fig.replaceChildren(photo);
    };
    var open = function (g) {
      idx = vis().indexOf(g);
      lb = document.createElement('div'); lb.className = 'lb'; lb.setAttribute('role', 'dialog'); lb.setAttribute('aria-label', 'Photo viewer');
      lb.innerHTML = '<button class="x" aria-label="Close">' + ic('x') + '</button><button class="pv" aria-label="Previous">' + ic('left') + '</button><button class="nx" aria-label="Next">' + ic('right') + '</button><figure></figure>';
      document.body.appendChild(lb); document.body.style.overflow = 'hidden'; show();
      lb.addEventListener('click', function (e) { if (e.target.closest('.x') || e.target === lb) close(); else if (e.target.closest('.pv')) { idx--; show() } else if (e.target.closest('.nx')) { idx++; show() } });
    };
    var close = function () { if (lb) { lb.remove(); lb = null; document.body.style.overflow = '' } };
    gal.addEventListener('click', function (e) { var g = e.target.closest('.gi'); if (g) open(g) });
    document.addEventListener('keydown', function (e) { if (!lb) return; if (e.key === 'Escape') close(); if (e.key === 'ArrowLeft') { idx--; show() } if (e.key === 'ArrowRight') { idx++; show() } });
  }
  /* real photos: any .art[data-img] gets its image */
  document.querySelectorAll('.art[data-img]').forEach(function (a) { a.style.backgroundImage = 'url(' + a.dataset.img + ')' });

  /* ---------- church locator ---------- */
  var mapbox = document.getElementById('mapbox');
  if (mapbox) {
    var pins = [].slice.call(mapbox.querySelectorAll('.pin')), cards = [].slice.call(document.querySelectorAll('.lc'));
    var det = document.getElementById('detail');
    var sel = function (i) {
      pins.forEach(function (p, k) { p.classList.toggle('on', k === i) }); cards.forEach(function (c, k) { c.classList.toggle('on', k === i) });
      var c = cards[i]; if (!c) return;
      det.querySelector('h3').textContent = c.dataset.n; det.querySelector('.ad').textContent = c.dataset.a; det.querySelector('.tm').textContent = c.dataset.t;
      det.querySelector('.dir').href = 'https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent(c.dataset.a);
      det.querySelector('.tel').href = 'tel:' + c.dataset.p.replace(/\s/g, ''); det.hidden = false;
    };
    cards.forEach(function (c, i) { c.onclick = function () { sel(i) } }); pins.forEach(function (p, i) { p.onclick = function () { sel(i) } });
    var s = document.getElementById('locq');
    if (s) s.oninput = function () {
      var v = s.value.toLowerCase(), n = 0;
      cards.forEach(function (c, i) { var ok = c.textContent.toLowerCase().indexOf(v) > -1 || c.dataset.a.toLowerCase().indexOf(v) > -1; c.hidden = !ok; pins[i].hidden = !ok; if (ok) n++ });
      document.getElementById('locEmpty').hidden = n > 0;
    };
    sel(0);
  }

  /* ---------- giving ---------- */
  var give = document.getElementById('give');
  if (give) {
    var presets = { USD: [10, 25, 50, 100], GBP: [10, 25, 50, 100], EUR: [10, 25, 50, 100], NGN: [5000, 10000, 25000, 50000], GHS: [50, 100, 250, 500] };
    var sym = { USD: '$', GBP: '£', EUR: '€', NGN: '₦', GHS: 'GH₵' };
    var amt = 50, freq = 'One time', cur = give.querySelector('#cur'), box = give.querySelector('.amts'), custom = give.querySelector('#custom');
    var fmt = function (n) { return (sym[cur.value] || '') + Number(n).toLocaleString('en-GB') };
    var sum = function () { document.querySelector('#sumAmt').textContent = amt ? fmt(amt) : '—'; document.querySelector('#sumFreq').textContent = freq; document.querySelector('#sumFund').textContent = give.querySelector('#fund').value };
    var draw = function () { var p = presets[cur.value]; box.innerHTML = p.map(function (v, i) { return '<button type="button" class="amt' + (v === amt ? ' on' : '') + '" data-v="' + v + '">' + fmt(v) + '</button>' }).join(''); sum() };
    window.kpGiveReset = function () { amt = presets[cur.value][1]; custom.value = ''; draw() };
    box.addEventListener('click', function (e) { var b = e.target.closest('.amt'); if (!b) return; amt = +b.dataset.v; custom.value = ''; draw() });
    custom.oninput = function () { amt = +custom.value || 0; box.querySelectorAll('.amt').forEach(function (b) { b.classList.remove('on') }); sum() };
    cur.onchange = function () { amt = presets[cur.value][1]; custom.value = ''; draw() };
    give.querySelector('#fund').onchange = sum;
    give.querySelectorAll('.seg button').forEach(function (b) { b.onclick = function () { give.querySelectorAll('.seg button').forEach(function (x) { x.classList.toggle('on', x === b) }); freq = b.dataset.v; sum() } });
    amt = presets[cur.value][1]; draw();
  }
})();

/* Online-only event banner opens and closes around its scheduled event time. */
(function () {
  var banner = document.getElementById('onlineEventBanner');
  if (!banner) return;
  var showAt = Date.parse(banner.getAttribute('data-online-show') || '');
  var startAt = Date.parse(banner.getAttribute('data-online-start') || '');
  var endAt = Date.parse(banner.getAttribute('data-online-end') || '');
  var label = banner.querySelector('[data-online-label]');
  function update() {
    var now = Date.now();
    var active = !isNaN(showAt) && !isNaN(endAt) && now >= showAt && now <= endAt;
    banner.hidden = !active;
    if (active) {
      var started = now >= startAt;
      banner.classList.toggle('soon', !started);
      if (label) label.textContent = started ? 'JOIN ONLINE NOW' : 'UPCOMING ONLINE';
    }
    var next = now < showAt ? showAt : now < startAt ? startAt : endAt + 1000;
    if (next > now) window.setTimeout(update, Math.min(next - now, 2147480000));
  }
  update();
})();

/* Live status only polls during a scheduled event window. */
(function () {
  var banner = document.getElementById('liveBanner');
  if (!banner || !window.fetch) return;

  var windows = [];
  var eventStart = Date.parse(banner.getAttribute('data-poll-start') || '');
  var eventEnd = Date.parse(banner.getAttribute('data-poll-end') || '');
  var liveNow = banner.getAttribute('data-live-now') === 'true';
  var liveDetectedInWindow = false;
  var timer = null, interval = null, pending = false;
  var pollEvery = 5 * 60 * 1000;

  function addWindow(start, end) {
    var now = Date.now();
    if (!start || !end || isNaN(start) || isNaN(end) || end <= now) return;
    if (!windows.some(function (item) { return item.start === start; })) windows.push({ start: start, end: end });
  }

  if (eventStart && eventEnd) addWindow(eventStart, eventEnd);

  function addYouTubeSchedule(value) {
    var scheduled = value ? Date.parse(value) : NaN;
    if (!scheduled || isNaN(scheduled)) return;
    addWindow(scheduled - 30 * 60 * 1000, scheduled + 3 * 60 * 60 * 1000);
  }

  var initialScheduled = document.getElementById('liveWhen');
  if (initialScheduled) addYouTubeSchedule(initialScheduled.getAttribute('datetime'));

  function inWindow(now) {
    return windows.some(function (item) { return now >= item.start && now <= item.end; });
  }

  liveDetectedInWindow = liveNow && inWindow(Date.now());

  function eligible() {
    var now = Date.now();
    return inWindow(now) || liveDetectedInWindow;
  }

  function showLive(stream) {
    banner.hidden = false;
    banner.classList.remove('soon');
    var wrap = banner.querySelector('.wrap');
    wrap.replaceChildren();
    var dot = document.createElement('span');
    dot.className = 'live-dot';
    dot.setAttribute('aria-hidden', 'true');
    var label = document.createElement('b');
    label.textContent = 'LIVE NOW';
    var title = document.createElement('span');
    title.className = 'lt';
    title.textContent = stream.title || 'KP Global live';
    var link = document.createElement('a');
    link.className = 'btn btn-p btn-s';
    link.href = stream.watch_url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = 'Watch live';
    wrap.append(dot, label, title, link);
  }

  function schedule(pollImmediately) {
    if (interval) { clearInterval(interval); interval = null; }
    if (timer) { clearTimeout(timer); timer = null; }
    var now = Date.now();
    windows = windows.filter(function (item) { return item.end > now; });
    if (eligible()) {
      if (pollImmediately) poll();
      interval = setInterval(function () {
        if (eligible()) poll();
        else schedule(false);
      }, pollEvery);
      return;
    }
    var nextStart = windows.map(function (item) { return item.start; })
      .filter(function (start) { return start > now; })
      .sort(function (a, b) { return a - b; })[0];
    if (nextStart) timer = setTimeout(function () { schedule(true); }, Math.min(nextStart - now, 2147480000));
  }

  function showUpcoming(stream) {
    if (!stream) { banner.hidden = true; return; }
    banner.hidden = false;
    banner.classList.add('soon');
    var wrap = banner.querySelector('.wrap');
    wrap.replaceChildren();
    var label = document.createElement('b');
    label.textContent = 'UPCOMING LIVE';
    var title = document.createElement('span');
    title.className = 'lt';
    title.textContent = stream.title || 'KP Global live';
    var time = document.createElement('time');
    time.dateTime = stream.scheduled_start || '';
    var date = new Date(stream.scheduled_start || '');
    if (!isNaN(date.getTime())) time.textContent = date.toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit', day: 'numeric', month: 'short' });
    var link = document.createElement('a');
    link.className = 'btn btn-o btn-s';
    link.href = stream.watch_url || (stream.video_id ? 'https://www.youtube.com/watch?v=' + encodeURIComponent(stream.video_id) : '#');
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = 'Set reminder';
    wrap.append(label, title, time, link);
  }

  function poll() {
    if (!eligible() || pending) return;
    pending = true;
    fetch('/sermons/live-status/', { headers: { Accept: 'application/json' } })
      .then(function (response) { return response.json(); })
      .then(function (data) {
        var now = Date.now();
        if (data.live) {
          liveNow = true;
          liveDetectedInWindow = liveDetectedInWindow || inWindow(now);
          showLive(data.live);
        } else {
          var serviceEnded = liveDetectedInWindow;
          liveNow = false;
          liveDetectedInWindow = false;
          if (serviceEnded) windows = windows.filter(function (item) { return item.start > now; });
          if (data.upcoming) addYouTubeSchedule(data.upcoming.scheduled_start);
          windows = windows.filter(function (item) { return item.end > now; });
          showUpcoming(data.upcoming);
          schedule(false);
        }
      })
      .catch(function () {})
      .finally(function () { pending = false; });
  }

  schedule(true);
  var scheduledTime = document.getElementById('liveWhen');
  if (scheduledTime) {
    var date = new Date(scheduledTime.getAttribute('datetime') || '');
    if (!isNaN(date.getTime())) scheduledTime.textContent = date.toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit', day: 'numeric', month: 'short' });
  }
})();

(function () {
  var sections = document.querySelectorAll('main section');
  if (!sections.length || !('IntersectionObserver' in window) || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    sections.forEach(function (section) { section.classList.add('is-visible'); });
    return;
  }
  sections.forEach(function (section) { section.setAttribute('data-reveal', ''); });
  var observer = new IntersectionObserver(function (entries) {
    entries.forEach(function (entry) {
      if (entry.isIntersecting) {
        entry.target.classList.add('is-visible');
        observer.unobserve(entry.target);
      }
    });
  }, { threshold: 0, rootMargin: '0px 0px -40px 0px' });
  sections.forEach(function (section) { observer.observe(section); });
})();
