/* Apple-style magnifying dock for /welcome/#dock.
   Pure vanilla JS port of @ibelick/dock (21st.dev) spring physics:
   - mass: 0.1, stiffness: 150, damping: 12
   - distance: 150, baseSize: 44, magnification: 72, iconRatio: 0.5
   - Zero dependencies, CSP-safe, self-stopping rAF loop, mouse/keyboard only.
   - Respects prefers-reduced-motion and falls back to a clean mobile pill bar <= 640px. */
(function () {
  "use strict";

  var dock = document.getElementById("dock");
  if (!dock) return;

  var CONFIG = {
    baseSize: 44,
    magnification: 72,
    distance: 150,
    mass: 0.1,
    stiffness: 150,
    damping: 12
  };

  var calm = window.matchMedia("(prefers-reduced-motion: reduce)");
  var narrow = window.matchMedia("(max-width: 640px)");
  var finePointer = window.matchMedia("(hover: hover) and (pointer: fine)");

  var buttons = Array.prototype.slice.call(dock.querySelectorAll(".pc-dock__btn"));
  var items = buttons.map(function (btn) {
    return {
      btn: btn,
      icon: btn.querySelector(".pc-dock__icon"),
      size: CONFIG.baseSize,
      velocity: 0,
      target: CONFIG.baseSize
    };
  });

  var mouseX = Infinity;
  var rafId = 0;
  var lastTime = 0;

  function canMagnify() {
    return !calm.matches && !narrow.matches && finePointer.matches;
  }

  function targetFor(item) {
    if (!canMagnify() || !isFinite(mouseX)) return CONFIG.baseSize;
    var rect = item.btn.getBoundingClientRect();
    var dist = Math.abs(mouseX - (rect.left + rect.width / 2));
    if (dist >= CONFIG.distance) return CONFIG.baseSize;
    var ratio = 1 - dist / CONFIG.distance;
    return CONFIG.baseSize + (CONFIG.magnification - CONFIG.baseSize) * ratio;
  }

  function applySize(item, size) {
    var px = size.toFixed(2) + "px";
    item.btn.style.width = px;
    item.btn.style.height = px;
    if (item.icon) {
      var iconPx = (size / 2).toFixed(2) + "px";
      item.icon.style.width = iconPx;
      item.icon.style.height = iconPx;
    }
  }

  function resetSizes() {
    mouseX = Infinity;
    items.forEach(function (item) {
      item.target = CONFIG.baseSize;
      item.size = CONFIG.baseSize;
      item.velocity = 0;
      item.btn.classList.remove("is-hovered");
      item.btn.style.width = "";
      item.btn.style.height = "";
      if (item.icon) {
        item.icon.style.width = "";
        item.icon.style.height = "";
      }
    });
  }

  function tick(now) {
    var frameDt = Math.min(0.032, Math.max(0.001, (now - lastTime) / 1000));
    lastTime = now;
    // Substep explicit integration so Framer Motion's stiff spring (k/m = 1500, c/m = 120) stays rock-solid
    var substeps = 8;
    var dt = frameDt / substeps;

    var moving = false;
    items.forEach(function (item) {
      item.target = targetFor(item);
      for (var s = 0; s < substeps; s++) {
        var force = (item.target - item.size) * CONFIG.stiffness;
        var dampingForce = item.velocity * CONFIG.damping;
        var accel = (force - dampingForce) / CONFIG.mass;
        item.velocity += accel * dt;
        item.size += item.velocity * dt;
      }

      if (Math.abs(item.target - item.size) > 0.12 || Math.abs(item.velocity) > 0.4) {
        moving = true;
      } else {
        item.size = item.target;
        item.velocity = 0;
      }
      applySize(item, item.size);
    });

    rafId = moving ? requestAnimationFrame(tick) : 0;
  }

  function wake() {
    if (!rafId) {
      lastTime = performance.now();
      rafId = requestAnimationFrame(tick);
    }
  }

  dock.addEventListener("pointermove", function (event) {
    if (event.pointerType !== "mouse" || !canMagnify()) return;
    mouseX = event.clientX;
    wake();
  }, { passive: true });

  dock.addEventListener("pointerleave", function () {
    mouseX = Infinity;
    items.forEach(function (item) { item.btn.classList.remove("is-hovered"); });
    if (canMagnify()) wake();
  });

  items.forEach(function (item) {
    item.btn.addEventListener("pointerenter", function (event) {
      if (event.pointerType === "mouse") item.btn.classList.add("is-hovered");
    });
    item.btn.addEventListener("pointerleave", function () {
      item.btn.classList.remove("is-hovered");
    });
    item.btn.addEventListener("focus", function () {
      if (!canMagnify()) return;
      var rect = item.btn.getBoundingClientRect();
      mouseX = rect.left + rect.width / 2;
      wake();
    });
    item.btn.addEventListener("blur", function () {
      mouseX = Infinity;
      if (canMagnify()) wake();
    });
  });

  function onMediaChange() {
    if (!canMagnify()) {
      if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
      resetSizes();
    }
  }

  calm.addEventListener("change", onMediaChange);
  narrow.addEventListener("change", onMediaChange);
  finePointer.addEventListener("change", onMediaChange);
})();
