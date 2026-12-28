/* Warm light: a soft peach glow that follows the mouse over the creator pages (styles: backdrop.css).

   - Only for a real mouse or trackpad. Phones and tablets never see it.
   - Off for people who ask their computer for less movement, also when they switch that on later.
   - It never catches a click, and it runs only while the light is still catching up with the mouse.
*/
(function () {
  "use strict";

  var calm = window.matchMedia("(prefers-reduced-motion: reduce)");
  var lamp = null, request = 0, last = 0;
  var x = 0, y = 0, show = 0;                      // where the light is, and how bright (0 to 1)
  var mouse = { x: 0, y: 0, here: false };         // where it wants to be

  // The same speed on every screen, however many pictures a second it shows.
  function near(speed, seconds) { return 1 - Math.exp(-speed * seconds); }

  function step(now) {
    var seconds = Math.min(0.05, Math.max(0.001, (now - last) / 1000)), want = mouse.here ? 1 : 0;
    last = now;
    x += (mouse.x - x) * near(7, seconds);
    y += (mouse.y - y) * near(7, seconds);
    show += (want - show) * near(5, seconds);
    lamp.style.transform = "translate(" + x.toFixed(1) + "px," + y.toFixed(1) + "px)";
    lamp.style.opacity = show.toFixed(3);
    var left = Math.abs(mouse.x - x) + Math.abs(mouse.y - y) + Math.abs(want - show) * 50;
    request = left > 0.2 ? requestAnimationFrame(step) : 0;
  }

  function wake() {
    if (request || !lamp) return;
    last = performance.now();
    request = requestAnimationFrame(step);
  }

  function move(event) {
    if (event.pointerType !== "mouse" || calm.matches) return;
    if (!lamp) {
      lamp = document.createElement("div");
      lamp.className = "pc-warm-light";
      lamp.setAttribute("aria-hidden", "true");
      document.body.append(lamp);
    }
    if (!mouse.here && show < 0.02) { x = event.clientX; y = event.clientY; } // appears where the mouse is
    mouse.x = event.clientX;
    mouse.y = event.clientY;
    mouse.here = true;
    wake();
  }

  function leave() { mouse.here = false; wake(); }

  document.addEventListener("pointermove", move, { passive: true });
  document.documentElement.addEventListener("pointerleave", leave);
  calm.addEventListener("change", leave);
})();
