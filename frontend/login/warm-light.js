/* Warm light: a soft peach glow that follows the mouse inside the box or button it is over (styles: backdrop.css).

   - It is cut to the shape of that box, so it never falls on the wall or on the leaves.
   - Only for a real mouse or trackpad. Phones and tablets never see it.
   - Off for people who ask their computer for less movement, also when they switch that on later.
   - It never catches a click, and it runs only while the light is still catching up with the mouse.
*/
(function () {
  "use strict";

  // What counts as a box or button. Inside a card its buttons share the card's light: the outermost one wins.
  var BOXES = ".pc-island, .pc-auth-card, .pc-stage-card, .pc-topbar, .pc-dock, .pc-card, .pc-status, .pc-plat-switch, .pc-tool-btn, button";

  var calm = window.matchMedia("(prefers-reduced-motion: reduce)");
  var frame = null, glow = null, request = 0, last = 0;
  var box = null, next = null;                     // the box that is lit, and the one the mouse is over now
  var x = 0, y = 0, show = 0;                      // where the light is, and how bright (0 to 1)
  var mouse = { x: 0, y: 0, here: false };         // where it wants to be

  // The same speed on every screen, however many pictures a second it shows.
  function near(speed, seconds) { return 1 - Math.exp(-speed * seconds); }

  function boxOf(element) {
    var found = null;
    for (var at = element && element.closest(BOXES); at; at = at.parentElement && at.parentElement.closest(BOXES)) found = at;
    return found;
  }

  // Bars that stay on screen while the page scrolls.
  function isPinned(element) {
    for (; element && element !== document.body; element = element.parentElement) {
      if (/fixed|sticky/.test(getComputedStyle(element).position)) return true;
    }
    return false;
  }

  function light(element) {
    box = element;
    watch.disconnect();
    if (!box) return;
    watch.observe(box);
    watch.observe(document.body);
    x = mouse.x; // the light comes on where the mouse is
    y = mouse.y;
    frame.style.borderRadius = getComputedStyle(box).borderRadius;
    frame.classList.toggle("is-pinned", isPinned(box));
  }

  // Lay the frame exactly over the box. In a card it scrolls along with the page; over a bar it stays with the bar.
  function place() {
    var at = box.getBoundingClientRect(), pinned = frame.classList.contains("is-pinned");
    frame.style.left = at.left + (pinned ? 0 : window.scrollX) + "px";
    frame.style.top = at.top + (pinned ? 0 : window.scrollY) + "px";
    frame.style.width = at.width + "px";
    frame.style.height = at.height + "px";
    glow.style.transform = "translate(" + (x - at.left).toFixed(1) + "px," + (y - at.top).toFixed(1) + "px)";
  }

  function step(now) {
    var seconds = Math.min(0.05, Math.max(0.001, (now - last) / 1000));
    last = now;
    if (box !== next && (show < 0.02 || !box || !box.isConnected)) { show = 0; light(next); }
    var want = box && box === next ? 1 : 0; // another box: this light goes out first
    show += (want - show) * near(want ? 6 : 16, seconds);
    if (want) {
      x += (mouse.x - x) * near(9, seconds);
      y += (mouse.y - y) * near(9, seconds);
    }
    if (box) place();
    frame.style.opacity = box ? show.toFixed(3) : "0";
    var left = box !== next || Math.abs(want - show) * 50 + (want ? Math.abs(mouse.x - x) + Math.abs(mouse.y - y) : 0) > 0.2;
    request = left ? requestAnimationFrame(step) : 0;
  }

  function wake() {
    if (request || !frame) return;
    last = performance.now();
    request = requestAnimationFrame(step);
  }

  function aim(element) { next = boxOf(element); wake(); }

  // The page moved or changed under a mouse that stands still: look again what is there.
  function look() { if (mouse.here) aim(document.elementFromPoint(mouse.x, mouse.y)); }
  var watch = new ResizeObserver(look);

  function move(event) {
    if (event.pointerType !== "mouse" || calm.matches) return;
    if (!frame) {
      frame = document.createElement("div");
      frame.className = "pc-warm-light";
      frame.setAttribute("aria-hidden", "true");
      glow = document.createElement("div");
      glow.className = "pc-warm-light__glow";
      frame.append(glow);
      document.body.append(frame);
    }
    mouse.x = event.clientX;
    mouse.y = event.clientY;
    mouse.here = true;
    aim(event.target);
  }

  function leave() { mouse.here = false; aim(null); }

  document.addEventListener("pointermove", move, { passive: true });
  document.addEventListener("scroll", look, { passive: true, capture: true });
  document.documentElement.addEventListener("pointerleave", leave);
  calm.addEventListener("change", leave);
})();
