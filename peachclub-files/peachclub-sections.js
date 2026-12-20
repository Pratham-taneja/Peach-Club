/* peach club. sections ported from v5: the FAQ query form and the services list/icons.
   Vanilla JS, no dependencies. */
(function () {
  var d = document;
  var $ = function (s) { return d.querySelector(s); };
  var $$ = function (s) { return Array.prototype.slice.call(d.querySelectorAll(s)); };

  // ------------------------------------------------------- query form
  // Sends straight to the inbox through FormSubmit (formsubmit.co): no account or server needed.
  // The FIRST submission triggers a one-time activation email to the inbox below; click
  // "Activate Form" in it and every query after that is delivered. After activating, FormSubmit
  // also shows a random alias you can paste in place of the address so it isn't in the page source.
  var INBOX = 'peachclub.in@gmail.com';
  var ENDPOINT = 'https://formsubmit.co/ajax/' + INBOX;

  var form = $('[data-query]');
  if (form) {
    var btn = form.querySelector('button[type="submit"]');
    var label = form.querySelector('[data-btn-label]');
    var status = form.querySelector('[data-status]');
    var statusHTML = status.innerHTML;

    function setStatus(text, isError) {
      status.textContent = text;
      status.style.color = isError ? '#A6263E' : '#58434B';
      if (isError) {
        status.appendChild(d.createTextNode(' '));
        var a = d.createElement('a');
        a.href = 'mailto:' + INBOX; a.textContent = INBOX;
        a.style.cssText = 'color:#151113;font-weight:600;text-decoration:underline';
        status.appendChild(a);
      }
    }

    // Brand / creator switch: only the chosen side's fields are enabled (and so sent)
    function syncSide() {
      var checked = form.querySelector('input[name="side"]:checked');
      var side = checked ? checked.value : 'brand';
      $$('[data-group]').forEach(function (g) { g.disabled = g.getAttribute('data-group') !== side; });
    }
    form.addEventListener('change', function (e) { if (e.target.name === 'side') syncSide(); });
    $$('[data-pick]').forEach(function (a) {
      a.addEventListener('click', function () {
        var r = form.querySelector('input[name="side"][value="' + a.getAttribute('data-pick') + '"]');
        if (!r) return;
        r.checked = true; form.dataset.state = ''; syncSide();
        setTimeout(function () { form.querySelector('input[name="name"]').focus({ preventScroll: true }); }, 500);
      });
    });
    syncSide();

    form.addEventListener('submit', function (e) {
      e.preventDefault();
      if (form.dataset.state === 'sending') return;
      if (!form.checkValidity()) { form.reportValidity(); return; }
      var fd = new FormData(form);
      if (fd.get('_honey')) return; // filled by bots only
      var side = fd.get('side') === 'creator' ? 'creator' : 'brand';
      var name = String(fd.get('name')).trim();
      var payload = { side: side === 'creator' ? 'Creator' : 'Brand', name: name, email: String(fd.get('email')).trim() };
      var extra = '';
      if (side === 'brand') {
        var brand = String(fd.get('brand') || '').trim();
        payload.brand = brand || '-';
        payload.looking_for = fd.getAll('need').join(', ') || 'Not specified';
        extra = brand ? ' (' + brand + ')' : '';
      } else {
        var handle = String(fd.get('handle') || '').trim();
        payload.handle = handle || '-';
        payload.platforms = fd.getAll('platform').join(', ') || 'Not specified';
        extra = handle ? ' (' + handle + ')' : '';
      }
      payload.message = String(fd.get('message')).trim();
      payload._subject = 'New peach club. ' + side + ' query from ' + name + extra;
      payload._template = 'table';

      form.dataset.state = 'sending';
      btn.disabled = true; label.textContent = 'Sending…';
      status.innerHTML = statusHTML; status.style.color = '';

      fetch(ENDPOINT, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify(payload)
      })
        .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { return { ok: r.ok, j: j }; }); })
        .then(function (res) {
          if (!res.ok || String(res.j.success) !== 'true') throw new Error(res.j.message || 'Send failed');
          form.querySelector('[data-sent-msg]').textContent =
            'Thanks, ' + name.split(' ')[0] + '! Your note is with peach club, and we’ll reply to ' + payload.email + '.';
          form.dataset.state = 'sent';
          form.reset(); syncSide();
          var again = form.querySelector('[data-again]'); if (again) again.focus();
        })
        .catch(function () {
          form.dataset.state = '';
          setStatus('That didn’t send. Please try again, or email us at', true);
        })
        .then(function () { btn.disabled = false; label.textContent = 'Send query'; });
    });

    var againBtn = form.querySelector('[data-again]');
    if (againBtn) againBtn.addEventListener('click', function () {
      form.dataset.state = '';
      status.innerHTML = statusHTML; status.style.color = '';
      form.querySelector('input[name="name"]').focus();
    });
  }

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
