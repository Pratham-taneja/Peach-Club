  (function initPeachClub() {
    var storyWrap = document.getElementById('story');
    var stage = document.getElementById('stage');
    var paradeStage = document.getElementById('parade-stage');
    var jumpersLayer = document.getElementById('jumpers-layer');
    var stageGlow = document.getElementById('stage-glow');
    var island = document.getElementById('pc-island');
    var pillBg = document.getElementById('island-pillbg');
    var rightControls = document.getElementById('right-controls');
    var logoSlot = document.getElementById('island-logo-slot');
    var logoImg = document.getElementById('island-logo-img');
    var tagDiv = document.getElementById('island-tag-div');
    var islandTag = document.getElementById('island-tagline');
    var taglineMorph = document.getElementById('tagline-morph');
    var scrollHint = document.getElementById('scroll-hint');

    var glyphEls = Array.prototype.slice.call(document.querySelectorAll('.pc-glyph'));
    var jumperEls = Array.prototype.slice.call(document.querySelectorAll('.pc-jumper'));
    var reduceMQ = window.matchMedia('(prefers-reduced-motion: reduce)');
    var entryDelay = reduceMQ.matches ? 0 : 0.42;

    function clamp01(v) { return v < 0 ? 0 : v > 1 ? 1 : v; }
    function lerp(a, b, t) { return a + (b - a) * t; }
    function easeOutCubic(t) { return 1 - Math.pow(1 - clamp01(t), 3); }
    function easeInOutCubic(t) {
      t = clamp01(t);
      return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;
    }

    var metrics = {
      vw: 1440, vh: 900,
      isMob: false,
      morphDist: 760, holdDist: 120, dockTagDist: 560,
      heroCenterX: 720, heroCenterY: 418, heroW: 1098, heroH: 691,
      pillTargetW: 1160, pillRightW: 620, pillH: 62,
      slotCenterX: 195, slotCenterY: 47, slotScale: 0.052,
      tagStartY: 750, tagMidY: 220, tagStartScale: 0.34, tagMidScale: 1.0,
      tagSlotCenterX: 350, tagSlotCenterY: 47, tagSlotScale: 0.22
    };
    var pads = [];
    var legs = [];

    if (scrollHint) {
      scrollHint.addEventListener('click', function () {
        window.scrollTo({
          top: metrics.morphDist,
          behavior: reduceMQ.matches ? 'auto' : 'smooth'
        });
      });
    }

    var storyLink = document.querySelector('a[href="#story"]');
    if (storyLink) {
      storyLink.addEventListener('click', function (e) {
        e.preventDefault();
        window.scrollTo({
          top: metrics.isMob ? metrics.morphDist + 20 : metrics.morphDist + metrics.dockTagDist,
          behavior: reduceMQ.matches ? 'auto' : 'smooth'
        });
      });
    }

    function measureAll() {
      metrics.vw = window.innerWidth;
      metrics.vh = window.innerHeight;
      metrics.isMob = metrics.vw <= 960;
      metrics.morphDist = Math.max(460, Math.round(metrics.vh - (metrics.isMob ? 90 : 110)));
      metrics.holdDist = 0;
      metrics.dockTagDist = metrics.isMob ? 180 : 280;
      if (storyWrap) {
        var dockExtra = Math.max(170, metrics.morphDist + metrics.dockTagDist - metrics.vh + 40);
        storyWrap.style.setProperty('--pc-dock-dist', dockExtra + 'px');
      }

      var isMob = metrics.isMob;
      var pillMax = isMob ? Math.round(metrics.vw * 0.92) : Math.min(Math.round(metrics.vw * 0.92), 1160);
      var pillH = isMob ? 56 : 62;
      metrics.pillTargetW = pillMax;
      metrics.pillH = pillH;

      // Natural right-controls bar width at p = 0 (nav + buttons without logo padding)
      var rcRect = rightControls.getBoundingClientRect();
      metrics.pillRightW = Math.min(pillMax, Math.ceil(rcRect.width) + (isMob ? 28 : 42));

      // Measure un-transformed natural size of `.pc-parade-stage` cleanly
      var prevTransform = paradeStage.style.transform;
      var prevOpacity = paradeStage.style.opacity;
      paradeStage.style.transform = 'translate3d(-50%, -50%, 0)';
      var pr = paradeStage.getBoundingClientRect();
      metrics.heroCenterX = metrics.vw * 0.5;
      metrics.heroCenterY = metrics.vh * 0.465;
      metrics.heroW = pr.width || 1098;
      metrics.heroH = pr.height || 691;

      // Measure destination left logo & tagline slots inside full-width pill without flickering
      var prevW = island.style.width;
      island.style.width = pillMax + 'px';
      var lr = logoSlot.getBoundingClientRect();
      metrics.slotCenterX = lr.left + lr.width * 0.5;
      metrics.slotCenterY = 16 + pillH * 0.5;
      metrics.slotScale = (lr.height || 34) / Math.max(metrics.heroH, 100);

      var prevTagTr = taglineMorph.style.transform;
      taglineMorph.style.transform = 'translate3d(-50%, 0, 0)';
      var tr = taglineMorph.getBoundingClientRect();
      var nativeW = tr.width || 960;
      var nativeH = tr.height || 54;
      taglineMorph.style.transform = prevTagTr;

      if (!isMob) {
        var itRect = islandTag.getBoundingClientRect();
        metrics.tagSlotCenterX = itRect.left + itRect.width * 0.5;
        metrics.tagSlotCenterY = (itRect.top + itRect.height * 0.5) - nativeH * 0.5;
        metrics.tagSlotScale = (itRect.width || 225) / Math.max(nativeW, 300);
      }
      island.style.width = prevW;

      metrics.tagStartScale = isMob ? Math.min(0.46, Math.max(0.32, metrics.vw * 0.86 / Math.max(nativeW, 280))) : 0.34;
      var logoBottomY = pr.bottom;
      var scaledHalfH = (nativeH * metrics.tagStartScale) * 0.5;
      metrics.tagStartY = logoBottomY + Math.max(14, metrics.vh * 0.022) + scaledHalfH - nativeH * 0.5;
      metrics.tagMidScale = 1.0;
      metrics.tagMidY = isMob ? (16 + pillH + 26) : (16 + pillH + 34);

      // Measure letter landing pads cleanly (fixed hero box at top of viewport)
      pads = glyphEls.map(function (el) {
        var r = el.getBoundingClientRect();
        var topFrac = parseFloat(el.getAttribute('data-top')) || 0.22;
        return {
          x: r.left + r.width * 0.5,
          y: r.top + r.height * topFrac + 2
        };
      });
      paradeStage.style.transform = prevTransform;
      paradeStage.style.opacity = prevOpacity;

      var offX = Math.max(110, metrics.vw * 0.09);
      var p = pads;
      legs = [
        { x0: -offX, y0: p[0].y - 18, x1: p[0].x, y1: p[0].y, target: 0, row: 1 },
        { x0: p[0].x, y0: p[0].y, x1: p[1].x, y1: p[1].y, target: 1, row: 1 },
        { x0: p[1].x, y0: p[1].y, x1: p[2].x, y1: p[2].y, target: 2, row: 1 },
        { x0: p[2].x, y0: p[2].y, x1: p[3].x, y1: p[3].y, target: 3, row: 1 },
        { x0: p[3].x, y0: p[3].y, x1: p[4].x, y1: p[4].y, target: 4, row: 1 },
        { x0: p[4].x, y0: p[4].y, x1: metrics.vw + offX, y1: p[4].y + 12, target: -1, row: 1 },
        { x0: -offX, y0: p[5].y - 18, x1: p[5].x, y1: p[5].y, target: 5, row: 2 },
        { x0: p[5].x, y0: p[5].y, x1: p[6].x, y1: p[6].y, target: 6, row: 2 },
        { x0: p[6].x, y0: p[6].y, x1: p[7].x, y1: p[7].y, target: 7, row: 2 },
        { x0: p[7].x, y0: p[7].y, x1: p[8].x, y1: p[8].y, target: 8, row: 2 },
        { x0: p[8].x, y0: p[8].y, x1: p[9].x, y1: p[9].y, target: 9, row: 2 },
        { x0: p[9].x, y0: p[9].y, x1: metrics.vw + offX, y1: p[9].y - 18, target: -1, row: 2 }
      ];
    }

    var scrollP = 0;

    function renderScrollMorph() {
      var y = window.scrollY || window.pageYOffset || 0;
      var p1 = reduceMQ.matches ? (y > 80 ? 1 : 0) : clamp01(y / metrics.morphDist);
      var stage3Start = metrics.morphDist + metrics.holdDist;
      var p2 = reduceMQ.matches
        ? (y > 180 ? 1 : 0)
        : clamp01((y - stage3Start) / metrics.dockTagDist);
      scrollP = p1;

      // 1. Fade rolling icons, glow, and scroll arrow out cleanly on initial scroll
      var iconFade = 1 - easeOutCubic(clamp01(p1 / 0.24));
      jumpersLayer.style.opacity = iconFade.toFixed(3);
      jumpersLayer.style.transform = 'translate3d(0,' + (-22 * (1 - iconFade)).toFixed(1) + 'px,0)';
      stageGlow.style.opacity = (1 - easeOutCubic(clamp01(p1 / 0.55))).toFixed(3);

      if (scrollHint) {
        var shFade = 1 - easeOutCubic(clamp01(p1 / 0.18));
        scrollHint.style.opacity = shFade.toFixed(3);
        scrollHint.style.pointerEvents = shFade > 0.2 ? 'auto' : 'none';
        scrollHint.style.transform = 'translate3d(-50%,' + (-14 * (1 - shFade)).toFixed(1) + 'px,0)';
      }

      // 2. Top-Right Transparent Bar expands smoothly leftward into Constant Pill Box (`0 -> 0.76`)
      var pillForm = easeInOutCubic(clamp01(p1 / 0.76));
      var curPillW = lerp(metrics.pillRightW, metrics.pillTargetW, pillForm);
      island.style.width = curPillW.toFixed(1) + 'px';
      pillBg.style.opacity = easeOutCubic(clamp01((p1 - 0.08) / 0.45)).toFixed(3);

      if (p1 >= 0.88) island.classList.add('is-docked');
      else island.classList.remove('is-docked');

      // 3. Giant `peach club.` shrinks briskly (`0 -> 0.62`), then glides cleanly inside left seat (`0.16 -> 0.88`)
      var shrinkT = easeOutCubic(clamp01(p1 / 0.62));
      var moveT   = easeInOutCubic(clamp01((p1 - 0.16) / 0.72));
      var curScale = lerp(1, metrics.slotScale, shrinkT);
      var curX = lerp(metrics.heroCenterX, metrics.slotCenterX, moveT);
      var curY = lerp(metrics.heroCenterY, metrics.slotCenterY, moveT);
      var dx = curX - metrics.heroCenterX;
      var dy = curY - metrics.heroCenterY;

      var handoff = clamp01((p1 - 0.82) / 0.12);
      paradeStage.style.transform =
        'translate3d(calc(-50% + ' + dx.toFixed(2) + 'px), calc(-50% + ' + dy.toFixed(2) + 'px), 0) ' +
        'scale(' + curScale.toFixed(4) + ')';
      paradeStage.style.opacity = (1 - handoff).toFixed(3);
      logoImg.style.opacity = handoff.toFixed(3);

      // 4. Tagline Phase 1 -> 2 (grows centered onto Page 2 under Pill Box),
      //    then Phase 2 -> 3 (scroll further in Page 2 shrinks & glides beside `peach club.` inside Pill!)
      var tGrow = easeInOutCubic(clamp01(p1 / 0.96));
      var midX = metrics.vw * 0.5;
      var curTagScale = lerp(metrics.tagStartScale, metrics.tagMidScale, tGrow);
      var curTagX = midX;
      var curTagY = lerp(metrics.tagStartY, metrics.tagMidY, tGrow);
      var morphTagOp = 1;
      var pillTagOp = 0;

      if (!metrics.isMob && p2 > 0) {
        // Shrink briskly first (`0 -> 0.62`) while sliding cleanly into right-of-divider center (`0.12 -> 0.90`)
        var dockScaleT = easeOutCubic(clamp01(p2 / 0.62));
        var moveTagX   = easeInOutCubic(clamp01((p2 - 0.14) / 0.76));
        var moveTagY   = easeInOutCubic(clamp01(p2 / 0.88));
        curTagScale = lerp(metrics.tagMidScale, metrics.tagSlotScale, dockScaleT);
        curTagX = lerp(midX, metrics.tagSlotCenterX, moveTagX);
        curTagY = lerp(metrics.tagMidY, metrics.tagSlotCenterY, moveTagY);

        var tagHandoff = clamp01((p2 - 0.90) / 0.10);
        morphTagOp = 1 - tagHandoff;
        pillTagOp = tagHandoff;
      } else if (metrics.isMob && p2 > 0) {
        var mobFade = easeOutCubic(clamp01(p2 / 0.55));
        curTagY = metrics.tagMidY - 28 * mobFade;
        morphTagOp = 1 - mobFade;
      }

      var tagDx = curTagX - midX;
      taglineMorph.style.transform =
        'translate3d(calc(-50% + ' + tagDx.toFixed(1) + 'px), ' + curTagY.toFixed(1) + 'px, 0) ' +
        'scale(' + curTagScale.toFixed(4) + ')';
      taglineMorph.style.opacity = morphTagOp.toFixed(3);

      if (tagDiv) tagDiv.style.opacity = easeOutCubic(clamp01((p2 - 0.78) / 0.20)).toFixed(3);
      if (islandTag) islandTag.style.opacity = pillTagOp.toFixed(3);

      if (p1 < 0.28) ensureParade();
    }

    var scrollRaf = false;
    window.addEventListener('scroll', function () {
      if (!scrollRaf) {
        scrollRaf = true;
        requestAnimationFrame(function () {
          scrollRaf = false;
          renderScrollMorph();
        });
      }
    }, { passive: true });

    // Rolling Social Icons Parade
    var rafId = 0;
    var impulses = new Float32Array(10);
    var lastStrike = new Array(jumperEls.length).fill('');
    var HOP_SEC = 0.68;
    var ACTIVE_LEGS = 12;
    var CYCLE_SLOTS = 18;
    var CYCLE_SEC = HOP_SEC * CYCLE_SLOTS;
    var STAGGER_SLOTS = CYCLE_SLOTS / jumperEls.length;
    var startAt = performance.now();
    var lastNow = startAt;

    function placeReduced() {
      if (!pads.length) measureAll();
      var slots = [0, 1, 2, 4, 5, 8];
      for (var i = 0; i < jumperEls.length; i++) {
        var pad = pads[slots[i % slots.length]];
        var el = jumperEls[i];
        el.style.opacity = '1';
        el.style.transform = 'translate3d(' + pad.x.toFixed(1) + 'px,' + (pad.y - 12).toFixed(1) + 'px,0)';
      }
    }

    glyphEls.forEach(function (gEl, idx) {
      gEl.addEventListener('click', function () {
        if (scrollP < 0.2) impulses[idx] = 1.0;
      });
    });

    function tickParade(now) {
      rafId = 0;
      if (reduceMQ.matches) { placeReduced(); return; }
      if (document.hidden || scrollP >= 0.28) return;
      if (!legs.length) measureAll();

      var dt = Math.min(0.05, Math.max(0.001, (now - lastNow) / 1000));
      lastNow = now;
      var elapsed = (now - startAt) / 1000 - entryDelay;

      for (var i = 0; i < jumperEls.length; i++) {
        var rawSec = elapsed - i * STAGGER_SLOTS * HOP_SEC;
        var je = jumperEls[i];
        if (rawSec < 0) {
          je.style.opacity = '0';
          continue;
        }
        var tMod = rawSec % CYCLE_SEC;
        var slotFloat = tMod / HOP_SEC;
        var legIdx = Math.floor(slotFloat);

        if (legIdx >= ACTIVE_LEGS) {
          je.style.opacity = '0';
          continue;
        }

        var u = slotFloat - legIdx;
        var L = legs[legIdx];

        var span = Math.abs(L.x1 - L.x0);
        var arcH = L.row === 1
          ? Math.min(metrics.vh * 0.115, Math.max(48, span * 0.38 + 24))
          : Math.min(metrics.vh * 0.072, Math.max(34, span * 0.26 + 14));
        if (legIdx === 0 || legIdx === 5 || legIdx === 6 || legIdx === 11) {
          arcH = Math.min(metrics.vh * 0.068, 56);
        }

        var x = L.x0 + (L.x1 - L.x0) * u;
        var baseY = L.y0 + (L.y1 - L.y0) * u;
        var y = baseY - 4 * arcH * u * (1 - u);
        var rollDeg = u * 360;
        var onScreen = (x > -80) && (x < metrics.vw + 80);

        if (L.target >= 0 && u > 0.92) {
          var sKey = legIdx + ':' + Math.floor(rawSec / CYCLE_SEC);
          if (lastStrike[i] !== sKey) {
            lastStrike[i] = sKey;
            impulses[L.target] = 1.0;
          }
        }

        je.style.opacity = onScreen ? '1' : '0';
        if (onScreen) {
          je.style.transform =
            'translate3d(' + x.toFixed(1) + 'px,' + y.toFixed(1) + 'px,0) ' +
            'rotate(' + rollDeg.toFixed(1) + 'deg)';
        }
      }

      var decay = Math.pow(0.012, dt);
      for (var g = 0; g < 10; g++) {
        var amp = impulses[g];
        if (amp > 0.004 && scrollP < 0.15) {
          impulses[g] = amp * decay;
          var dy = amp * 6;
          var lsx = 1 + amp * 0.025;
          var lsy = 1 - amp * 0.04;
          glyphEls[g].style.transform =
            'translate3d(0,' + dy.toFixed(2) + 'px,0) scale(' + lsx.toFixed(3) + ',' + lsy.toFixed(3) + ')';
        } else if (amp !== 0) {
          impulses[g] = 0;
          glyphEls[g].style.transform = 'none';
        }
      }

      rafId = requestAnimationFrame(tickParade);
    }

    function ensureParade() {
      if (reduceMQ.matches) { placeReduced(); return; }
      if (!rafId && !document.hidden && scrollP < 0.28) {
        lastNow = performance.now();
        rafId = requestAnimationFrame(tickParade);
      }
    }

    function relayout() {
      measureAll();
      renderScrollMorph();
      if (reduceMQ.matches) placeReduced();
    }

    window.addEventListener('resize', relayout, { passive: true });
    window.addEventListener('load', relayout, { passive: true });
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(relayout);
    document.addEventListener('visibilitychange', ensureParade);

    measureAll();
    renderScrollMorph();
    ensureParade();

    /* Story phone DM chat & notification loop */
    var storySection = document.getElementById('story');
    var chat = storySection ? storySection.querySelector('[data-chat]') : null;
    var note = storySection ? storySection.querySelector('[data-note]') : null;

    var SCRIPT = [
      { at: 1, who: 'them', text: 'ok how are you getting SO many brand deals rn' },
      { at: 2, who: 'me',   text: 'honestly? i tried peach club' },
      { at: 3, until: 4, who: 'them', typing: true },
      { at: 4, who: 'them', text: 'wait what’s peach club' },
      { at: 5, who: 'me',   text: 'they match you with brands that actually get your scene' },
      { at: 7, who: 'me',   text: 'LOL it literally just happened again' },
      { at: 8, who: 'them', text: 'ok i’m signing up. send link' }
    ];
    var NOTE_FROM = 6;
    var NOTE_TO = 9;
    var STEPS = 12;
    var BEAT_MS = 1300;
    var step = 4;
    var chatTimer = null;

    function bubble(m) {
      var el = document.createElement('div');
      el.className = 'pc-m pc-m--' + m.who;
      el.dataset.at = String(m.at);
      if (m.typing) {
        el.innerHTML = '<div class="pc-typing"><span class="pc-dot"></span><span class="pc-dot" style="animation-delay:.16s"></span><span class="pc-dot" style="animation-delay:.32s"></span></div>';
      } else {
        el.textContent = m.text;
      }
      return el;
    }

    function showChat(s) {
      if (!chat || !note) return;
      var els = Array.prototype.slice.call(chat.querySelectorAll('.pc-m'));
      for (var i = 0; i < SCRIPT.length; i++) {
        var m = SCRIPT[i];
        var live = s >= m.at && (m.until === undefined || s < m.until);
        var match = null;
        for (var j = 0; j < els.length; j++) {
          if (Number(els[j].dataset.at) === m.at) { match = els[j]; break; }
        }
        if (live && !match) chat.appendChild(bubble(m));
        if (!live && match) match.remove();
      }
      note.classList.toggle('is-on', s >= NOTE_FROM && s <= NOTE_TO);
    }

    if (chat && note) {
      if (reduceMQ.matches) {
        showChat(NOTE_TO);
      } else {
        showChat(step);
        var startChatLoop = function () {
          if (chatTimer) return;
          chatTimer = window.setInterval(function () {
            step = (step + 1) % STEPS;
            showChat(step);
          }, BEAT_MS);
        };
        var stopChatLoop = function () {
          if (!chatTimer) return;
          window.clearInterval(chatTimer);
          chatTimer = null;
        };

        if ('IntersectionObserver' in window && storySection) {
          var io = new IntersectionObserver(function (entries) {
            entries.forEach(function (entry) {
              if (entry.isIntersecting) startChatLoop();
              else stopChatLoop();
            });
          }, { threshold: 0.15 });
          io.observe(storySection);
        } else {
          startChatLoop();
        }

        document.addEventListener('visibilitychange', function () {
          if (document.hidden) stopChatLoop();
        });
      }
    }

    /* Page 3 Community: Duplicate marquee list cleanly + drive curved creator portrait arcs & stat count-up */
    (function initCreators() {
      var sec = document.querySelector('[data-creators]');
      if (!sec) return;

      var catsTrack = sec.querySelector('[data-cats-track]');
      if (catsTrack && catsTrack.firstElementChild) {
        var dupList = catsTrack.firstElementChild.cloneNode(true);
        dupList.setAttribute('aria-hidden', 'true');
        catsTrack.appendChild(dupList);
      }

      var rows = Array.prototype.map.call(sec.querySelectorAll('[data-cr-row]'), function (el) {
        el.classList.add('is-live');
        return {
          el: el,
          cards: Array.prototype.slice.call(el.querySelectorAll('[data-cr-card]')),
          dir: el.getAttribute('data-cr-row') === 'top' ? 1 : -1
        };
      });

      var W = 1440, cw = 150, stepW = 170, vh = 900, crRaf = 0, active = false, t0 = performance.now();
      function measureCr() {
        W = sec.clientWidth || 1440;
        vh = window.innerHeight || 900;
        var c = rows.length && rows[0].cards[0];
        cw = c ? c.offsetWidth : 150;
        stepW = cw + Math.max(14, Math.round(cw * 0.14));
      }

      function paintCr(now) {
        var r = sec.getBoundingClientRect();
        var reduce = reduceMQ.matches;
        var e = clamp01((vh - r.top) / (vh * 0.85));
        e = reduce ? 1 : 1 - Math.pow(1 - e, 3);
        var t = reduce ? 0 : (now - t0) / 1000;
        var amp = (W < 760 ? 38 : 70) * e;
        var half = W * 0.5;
        for (var ri = 0; ri < rows.length; ri++) {
          var row = rows[ri];
          var n = row.cards.length;
          var L = n * stepW;
          var off = reduce ? 0 : t * 22 * row.dir;
          for (var i = 0; i < n; i++) {
            var card = row.cards[i];
            var x = ((i * stepW + off) % L + L) % L - (L - W) * 0.5;
            var u = Math.max(-1.35, Math.min(1.35, (x + cw * 0.5 - half) / half));
            var y = (row.dir > 0 ? -amp * u * u : amp * u * u) + (1 - e) * 46 * -row.dir;
            var rot = (row.dir > 0 ? -u : u) * 8 * e;
            var s = (0.9 + 0.1 * e) * (1 - 0.07 * Math.min(1, Math.abs(u)));
            card.style.transform = 'translate3d(' + x.toFixed(1) + 'px,' + y.toFixed(1) + 'px,0) rotate(' + rot.toFixed(2) + 'deg) scale(' + s.toFixed(3) + ')';
            card.style.opacity = (0.35 + 0.65 * e).toFixed(3);
            card.style.zIndex = String(50 - Math.round(Math.abs(u) * 20));
          }
        }
      }

      function loopCr(now) {
        crRaf = 0;
        paintCr(now);
        if (active && !document.hidden && !reduceMQ.matches) {
          crRaf = requestAnimationFrame(loopCr);
        }
      }
      function kickCr() {
        if (!crRaf) crRaf = requestAnimationFrame(loopCr);
      }
      function resizeCr() { measureCr(); kickCr(); }

      var nums = Array.prototype.slice.call(sec.querySelectorAll('[data-count]'));
      var counted = false;
      function runCount() {
        if (counted) return;
        counted = true;
        if (reduceMQ.matches) return;
        var start = performance.now();
        function frame(now) {
          var k = clamp01((now - start) / 1400);
          var ek = 1 - Math.pow(1 - k, 4);
          nums.forEach(function (el) {
            var target = Number(el.getAttribute('data-count')) || 0;
            el.textContent = Math.round(ek * target).toLocaleString('en-US') + (el.getAttribute('data-suffix') || '');
          });
          if (k < 1) requestAnimationFrame(frame);
        }
        requestAnimationFrame(frame);
      }

      if ('IntersectionObserver' in window) {
        var ioCr = new IntersectionObserver(function (en) {
          active = en[0].isIntersecting;
          if (active) kickCr();
        }, { rootMargin: '120px 0px' });
        ioCr.observe(sec);

        var statBox = sec.querySelector('[data-cr-stats]');
        if (statBox && !reduceMQ.matches) {
          if (statBox.getBoundingClientRect().top > (window.innerHeight || 900)) {
            nums.forEach(function (el) { el.textContent = '0' + (el.getAttribute('data-suffix') || ''); });
          }
          var ioStat = new IntersectionObserver(function (en) {
            if (en[0].isIntersecting) { runCount(); ioStat.disconnect(); }
          }, { threshold: 0.12 });
          ioStat.observe(statBox);
        }
      } else {
        active = true;
      }

      window.addEventListener('resize', resizeCr, { passive: true });
      window.addEventListener('scroll', kickCr, { passive: true });
      document.addEventListener('visibilitychange', function () {
        if (!document.hidden && active) kickCr();
      });
      Array.prototype.forEach.call(sec.querySelectorAll('[data-cr-card] img'), function (im) {
        if (!im.complete) im.addEventListener('load', resizeCr, { once: true });
      });

      measureCr();
      kickCr();
    })();

    /* Page 4 Past Work Showcase: 9 reels cycling left-to-right into centered iPhone (plays <= 5s only when active) */
    (function initWorkShowcase() {
      var PLAY_MS = 4800;
      var REELS = [
        { id: 1, title: 'Campaign Reel 01', poster: 'assets/reels/01-DRepUdNEjJx.jpg', videoSrc: 'assets/reels/01-DRepUdNEjJx.mp4' },
        { id: 2, title: 'Campaign Reel 02', poster: 'assets/reels/02-DafWpWupwQH.jpg', videoSrc: 'assets/reels/02-DafWpWupwQH.mp4' },
        { id: 3, title: 'Campaign Reel 03', poster: 'assets/reels/03-DciJdBjBvvd.jpg', videoSrc: 'assets/reels/03-DciJdBjBvvd.mp4' },
        { id: 4, title: 'Campaign Reel 04', poster: 'assets/reels/04-Dbf3yJ6BI7u.jpg', videoSrc: 'assets/reels/04-Dbf3yJ6BI7u.mp4' },
        { id: 5, title: 'Campaign Reel 05', poster: 'assets/reels/05-Da-m1MPJAhI.jpg', videoSrc: 'assets/reels/05-Da-m1MPJAhI.mp4' },
        { id: 6, title: 'Campaign Reel 06', poster: 'assets/reels/06-DV0zYsvCnZf.jpg', videoSrc: 'assets/reels/06-DV0zYsvCnZf.mp4' },
        { id: 7, title: 'Campaign Reel 07', poster: 'assets/reels/07-DPN19fyjxVw.jpg', videoSrc: 'assets/reels/07-DPN19fyjxVw.mp4' },
        { id: 8, title: 'Campaign Reel 08', poster: 'assets/reels/08-DcTTrWzS0PF.jpg', videoSrc: 'assets/reels/08-DcTTrWzS0PF.mp4' },
        { id: 9, title: 'Campaign Reel 09', poster: 'assets/reels/09-Db-Rp_DA-_t.jpg', videoSrc: 'assets/reels/09-Db-Rp_DA-_t.mp4' }
      ];

      var stageW = document.getElementById('pw-stage');
      var track = document.getElementById('pw-track');
      var dotsWrap = document.getElementById('pw-dots');
      var prevBtn = document.getElementById('pw-prev');
      var nextBtn = document.getElementById('pw-next');
      var counterEl = document.getElementById('pw-counter');
      var labelEl = document.getElementById('pw-active-label');
      if (!stageW || !track) return;

      var N = REELS.length;
      var activeIdx = 0;
      var lastDelta = new Array(N);
      var autoTimer = null;
      var isPaused = false;
      var isInView = false;

      function signedDelta(idx, active) {
        var d = (active - idx) % N;
        if (d < 0) d += N;
        if (d > N / 2) d -= N;
        return d;
      }

      function createReelEl(reel, idx) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'pw-reel';
        btn.style.setProperty('--pw-dur', PLAY_MS + 'ms');
        btn.setAttribute('aria-label', 'Play ' + reel.title);
        btn.innerHTML =
          '<div class="pw-reel__surface">' +
            '<img class="pw-reel__poster" src="' + reel.poster + '" alt="' + reel.title + '" width="720" height="1280" decoding="async">' +
            '<video class="pw-reel__video" muted playsinline loop preload="none" poster="' + reel.poster + '" src="' + reel.videoSrc + '"></video>' +
            '<div class="pw-scene__top"><div class="pw-progress-track"><div class="pw-progress-fill"></div></div></div>' +
          '</div>';

        var vid = btn.querySelector('video');
        if (vid) {
          vid.addEventListener('playing', function () {
            if (btn.classList.contains('is-active')) vid.classList.add('is-ready');
          });
          vid.addEventListener('canplay', function () {
            if (btn.classList.contains('is-active')) vid.classList.add('is-ready');
          });
        }
        btn.addEventListener('click', function () {
          if (idx !== activeIdx) {
            goTo(idx);
            restartAuto();
          }
        });
        return btn;
      }

      var reelEls = REELS.map(function (reel, i) {
        lastDelta[i] = signedDelta(i, 0);
        var el = createReelEl(reel, i);
        track.appendChild(el);
        return el;
      });

      var dotEls = REELS.map(function (reel, i) {
        var d = document.createElement('button');
        d.type = 'button';
        d.className = 'pw-dot';
        d.setAttribute('aria-label', 'Show ' + reel.title);
        d.addEventListener('click', function () {
          goTo(i);
          restartAuto();
        });
        dotsWrap.appendChild(d);
        return d;
      });

      function layoutReels(instantInit) {
        var vw = window.innerWidth;
        var isMob = vw <= 760;
        var stepX = isMob ? Math.max(178, vw * 0.48) : Math.min(220, vw * 0.165);
        var gapExtra = isMob ? 48 : 56;
        var anyWrapped = false;

        for (var i = 0; i < N; i++) {
          var el = reelEls[i];
          var d = signedDelta(i, activeIdx);
          var prevD = lastDelta[i];
          var absD = Math.abs(d);
          var wrapped = Math.abs(d - prevD) > 2;
          if (instantInit || wrapped) {
            el.classList.add('is-instant');
            anyWrapped = true;
          }

          var tx, ty, scale, op, z;
          if (d === 0) {
            tx = 0; ty = 0; scale = 1; op = 1; z = 30;
          } else {
            var sign = d < 0 ? -1 : 1;
            var clampedAbs = Math.min(absD, 4);
            tx = sign * (gapExtra + clampedAbs * stepX);
            ty = clampedAbs * (isMob ? 10 : 14);
            scale = absD === 1 ? 0.78 : absD === 2 ? 0.66 : absD === 3 ? 0.54 : 0.46;
            op = absD === 1 ? 0.64 : absD === 2 ? 0.42 : absD === 3 ? 0.24 : 0;
            z = 24 - clampedAbs * 4;
          }

          var visibleSide = absD <= 3;
          el.style.transform =
            'translate3d(calc(-50% + ' + tx.toFixed(1) + 'px), calc(-50% + ' + ty.toFixed(1) + 'px), 0) ' +
            'scale(' + scale.toFixed(3) + ')';
          el.style.opacity = op.toFixed(3);
          el.style.zIndex = String(z);
          el.style.pointerEvents = (d !== 0 && visibleSide) ? 'auto' : 'none';
          el.tabIndex = (d !== 0 && visibleSide) ? 0 : -1;
          el.setAttribute('aria-hidden', (d === 0 || visibleSide) ? 'false' : 'true');

          var isActive = (d === 0);
          el.classList.toggle('is-active', isActive);
          el.classList.remove('is-playing');

          var vid = el.querySelector('video');
          if (vid) {
            if (d === 0 || d === -1) vid.preload = 'auto';
            if (isActive && !reduceMQ.matches && !isPaused && isInView) {
              vid.currentTime = 0;
              if (vid.readyState >= 2) vid.classList.add('is-ready');
              var p = vid.play();
              if (p && p.catch) p.catch(function () {});
            } else {
              vid.pause();
              vid.classList.remove('is-ready');
              if (!isActive) vid.currentTime = 0;
            }
          }

          if (isActive && !reduceMQ.matches) {
            void el.offsetWidth;
            el.classList.add('is-playing');
          }

          lastDelta[i] = d;
          dotEls[i].classList.toggle('is-active', isActive);
        }

        if (anyWrapped || instantInit) {
          requestAnimationFrame(function () {
            for (var j = 0; j < N; j++) reelEls[j].classList.remove('is-instant');
          });
        }

        var cur = REELS[activeIdx];
        if (counterEl) counterEl.textContent = (activeIdx < 9 ? '0' : '') + (activeIdx + 1) + ' / ' + (N < 10 ? '0' : '') + N;
        if (labelEl) labelEl.textContent = cur.title;
      }

      function goTo(idx) {
        activeIdx = ((idx % N) + N) % N;
        layoutReels(false);
      }
      function nextFromLeft() { goTo(activeIdx + 1); }
      function stepBackward() { goTo(activeIdx - 1); }

      function stopAuto() {
        if (autoTimer) { clearInterval(autoTimer); autoTimer = null; }
      }
      function startAuto() {
        stopAuto();
        if (reduceMQ.matches || isPaused || !isInView) return;
        autoTimer = setInterval(nextFromLeft, PLAY_MS);
      }
      function restartAuto() { stopAuto(); startAuto(); }

      prevBtn.addEventListener('click', function () { stepBackward(); restartAuto(); });
      nextBtn.addEventListener('click', function () { nextFromLeft(); restartAuto(); });

      stageW.addEventListener('mouseenter', function () {
        isPaused = true;
        stageW.classList.add('is-paused');
        var v = reelEls[activeIdx].querySelector('video');
        if (v) v.pause();
        stopAuto();
      });
      stageW.addEventListener('mouseleave', function () {
        isPaused = false;
        stageW.classList.remove('is-paused');
        var v = reelEls[activeIdx].querySelector('video');
        if (v && !reduceMQ.matches && isInView) {
          var p = v.play();
          if (p && p.catch) p.catch(function () {});
        }
        startAuto();
      });

      window.addEventListener('resize', function () { layoutReels(true); }, { passive: true });
      document.addEventListener('visibilitychange', function () {
        if (document.hidden) stopAuto();
        else if (isInView) startAuto();
      });

      if ('IntersectionObserver' in window) {
        var ioW = new IntersectionObserver(function (entries) {
          isInView = entries[0].isIntersecting;
          var activeVid = reelEls[activeIdx].querySelector('video');
          if (isInView) {
            if (activeVid && !reduceMQ.matches && !isPaused) {
              if (activeVid.readyState >= 2) activeVid.classList.add('is-ready');
              var pr = activeVid.play();
              if (pr && pr.catch) pr.catch(function () {});
            }
            startAuto();
          } else {
            if (activeVid) activeVid.pause();
            stopAuto();
          }
        }, { threshold: 0.15 });
        ioW.observe(stageW);
      } else {
        isInView = true;
      }

      layoutReels(true);
    })();
  })();
