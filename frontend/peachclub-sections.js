/* peach club. sections ported from v5: the services list/icons.
   Vanilla JS, no dependencies. */
(function () {
  var d = document;
  var $ = function (s) { return d.querySelector(s); };
  var $$ = function (s) { return Array.prototype.slice.call(d.querySelectorAll(s)); };

  // The contact section links to a Google Form (landing_page.html, #contact); nothing to wire here.

  // SERVICES:START
  function initServices(d) {
    // Services: one service is active at a time; the left list and the visual on the right follow it.
    // Each item's progress bar runs for 5.5s and moves to the next when it finishes (paused on hover/focus).
    var sec = d.querySelector('[data-services]');
    if (!sec) return function () {};
    var rm = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
    var items = Array.prototype.slice.call(sec.querySelectorAll('.pc-sv-item'));
    var n = items.length, cur = -1, live = false;
    // Option F: real video reels; only the active one plays (muted, looping), the rest rest on their poster
    var vids = Array.prototype.slice.call(sec.querySelectorAll('.pc-vf-v'));
    var onPlay = function (e) {
      var v = e.target, bar = v.parentNode.querySelector('.pc-vf-prog i'); if (!bar) return;
      bar.style.animation = 'none'; void bar.offsetWidth; bar.style.animation = '';
      bar.style.animationDelay = (-v.currentTime) + 's'; bar.style.animationPlayState = 'running';
    };
    var onPause = function (e) { var bar = e.target.parentNode.querySelector('.pc-vf-prog i'); if (bar) bar.style.animationPlayState = 'paused'; };
    vids.forEach(function (v) {
      v.muted = true; v.defaultMuted = true; v.playsInline = true; v.setAttribute('muted', ''); v.setAttribute('playsinline', '');
      v.addEventListener('playing', onPlay); v.addEventListener('pause', onPause);
    });
    var syncVids = function (restart) {
      vids.forEach(function (v, k) {
        if (k === cur && live && !(rm && rm.matches)) {
          if (restart) { try { v.currentTime = 0; } catch (e) {} }
          var p = v.play(); if (p && p.catch) p.catch(function () {});
        } else if (!v.paused) v.pause();
      });
    };
    var set = function (i) {
      i = ((i % n) + n) % n;
      var changed = i !== cur;
      cur = i; sec.setAttribute('data-active', String(i));
      items.forEach(function (li, k) {
        var on = k === i, bar = li.querySelector('.pc-sv-bar i');
        li.classList.toggle('is-on', on);
        li.querySelector('.pc-sv-btn').setAttribute('aria-expanded', on ? 'true' : 'false');
        if (bar && on) { bar.style.animation = 'none'; void bar.offsetWidth; bar.style.animation = ''; }
      });
      Array.prototype.forEach.call(sec.querySelectorAll('[data-sv-i]'), function (el) {
        el.classList.toggle('is-on', +el.getAttribute('data-sv-i') === i);
      });
      syncVids(changed);
    };
    var onClick = function (e) {
      var t = e.target.closest ? e.target.closest('[data-sv],[data-sv-pick]') : null;
      if (!t || !sec.contains(t)) return;
      set(+(t.getAttribute('data-sv') || t.getAttribute('data-sv-pick')));
    };
    var onEnd = function (e) {
      if (e.animationName !== 'pc-sv-run' || (rm && rm.matches)) return;
      if (e.target.closest('.pc-sv-item') === items[cur]) set(cur + 1);
    };
    var pause = function () { sec.classList.add('is-paused'); };
    var resume = function () { if (!sec.contains(d.activeElement)) sec.classList.remove('is-paused'); };
    var vis = sec.querySelector('.pc-sv-copy');
    sec.addEventListener('click', onClick);
    sec.addEventListener('animationend', onEnd);
    vis.addEventListener('mouseenter', pause); vis.addEventListener('mouseleave', resume);
    sec.addEventListener('focusin', pause); sec.addEventListener('focusout', function () { setTimeout(resume, 0); });
    // Hold the cycle until the section is on screen, so it starts at 01
    var io = null;
    if (window.IntersectionObserver) {
      pause();
      io = new IntersectionObserver(function (en) {
        live = en[0].isIntersecting;
        if (live) { set(cur < 0 ? 0 : cur); sec.classList.remove('is-paused'); }
        else { sec.classList.add('is-paused'); syncVids(false); }
      }, { threshold: 0.35 });
      io.observe(sec);
    }
    else live = true;
    set(0);
    return function () {
      if (io) io.disconnect();
      live = false; syncVids(false);
      vids.forEach(function (v) { v.removeEventListener('playing', onPlay); v.removeEventListener('pause', onPause); });
      sec.removeEventListener('click', onClick); sec.removeEventListener('animationend', onEnd);
    };
  }
  initServices(d);
  // SERVICES:END
  // BRANDS:START
  // Brand strip: one row slides right-to-left forever (like HypeAuditor's, ~70px/s); the lens holds a copy of the
  // same row, scaled up around the lens centre, so whatever passes under the glass is magnified.
  (function initBrands() {
    var band = $('[data-bs]'); if (!band) return;
    var row = band.querySelector('[data-bs-row]'), zoom = band.querySelector('[data-bs-zoom]');
    var lens = band.querySelector('[data-bs-lens]'), lin = band.querySelector('[data-bs-lens-in]');
    var rmq = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
    var SPEED = 70, ZOOM = 1.6, setW = 0, x = 0, last = 0, raf = 0, on = false;
    var measure = function () {
      setW = row.firstElementChild.getBoundingClientRect().width;
      var lx = lens.offsetLeft, ly = lens.offsetTop, d = lens.offsetWidth;
      lin.style.left = -lx + 'px'; lin.style.top = -ly + 'px';
      lin.style.width = band.offsetWidth + 'px'; lin.style.height = band.offsetHeight + 'px';
      zoom.style.transformOrigin = (lx + d / 2) + 'px ' + (band.offsetHeight / 2) + 'px';
      paint();
    };
    var paint = function () {
      row.style.transform = 'translate3d(' + x + 'px,0,0)';
      zoom.style.transform = 'scale(' + ZOOM + ') translate3d(' + x + 'px,0,0)';
    };
    var tick = function (now) {
      raf = 0;
      var dt = last ? Math.min(now - last, 64) : 16; last = now;
      if (setW) { x -= SPEED * dt / 1000; if (x <= -setW) x += setW; }
      paint();
      if (on && !(rmq && rmq.matches)) raf = requestAnimationFrame(tick);
    };
    var start = function () { if (!raf && !(rmq && rmq.matches)) { last = 0; raf = requestAnimationFrame(tick); } };
    if (window.IntersectionObserver) {
      new IntersectionObserver(function (en) { on = en[0].isIntersecting; if (on) start(); }, { rootMargin: '80px 0px' }).observe(band);
    } else { on = true; start(); }
    window.addEventListener('resize', measure, { passive: true });
    if (d.fonts && d.fonts.ready) d.fonts.ready.then(measure);
    measure();
  })();
  // BRANDS:END
})();
