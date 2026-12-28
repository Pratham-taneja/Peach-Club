/* The peach tree behind the creator pages: branches that sway slowly on a sunlit blush wall.

   Every page that has <div class="pc-backdrop" aria-hidden="true"></div> gets it (styles: backdrop.css).
   Own code, no libraries, no picture files.

   - Sharp at any size: each branch is drawn once, at the screen's own pixel density, and drawn again
     only when the window changes size a lot.
   - Cheap while it sways: nothing is redrawn. The browser only turns the finished pictures (CSS).
   - Alive near the mouse: leaves bend away from the cursor, get carried along when it brushes past, and
     swing back to rest. Only branches with a moving leaf are put together again, from ready-made leaves.
   - Never in the way: drawing waits until the page is idle, one branch at a time.
   - People who ask for less movement get the same tree, standing still (backdrop.css and calm below).
*/
(function () {
  "use strict";

  /* Where each branch grows from, and how it hangs. Sizes are for a window of 900 px; fit() scales them.
     turn: direction in degrees. leaves, leaf: how many, and how long. sway: seconds, by: degrees.
     Strong ones are near, faint ones are further away. They are listed back to front. */
  var BRANCHES = [
    { x: "-120px", y: "calc(100% + 30px)", turn: -22, length: 560, curve: -80, leaves: 14, leaf: 210, shade: 0.4, sway: 19, by: -2.1 },
    { x: "30%", y: "-110px", turn: 62, length: 380, curve: 70, leaves: 12, leaf: 160, shade: 0.34, sway: 21, by: 1.9 },
    { x: "84%", y: "calc(100% + 80px)", turn: -128, length: 420, curve: 80, leaves: 12, leaf: 180, shade: 0.36, sway: 18, by: 2 },
    { x: "calc(100% + 90px)", y: "44%", turn: 152, length: 430, curve: -90, leaves: 13, leaf: 170, shade: 0.5, sway: 16, by: -1.9 },
    { x: "-46px", y: "82%", turn: -68, length: 560, curve: 120, leaves: 19, leaf: 145, shade: 0.72, sway: 15, by: 1.7 },
    { x: "calc(100% + 34px)", y: "-70px", turn: 116, length: 600, curve: 130, leaves: 21, leaf: 150, shade: 0.76, sway: 13, by: 1.5 }
  ];

  var SUN = { x: 0.6, y: -0.8 }; // the light comes from the top right, like the light on the wall
  // Rose leaves, some a touch more peach: [turned away from the sun, in full sun].
  var ROSE = [[214, 122, 148], [252, 200, 209]], PEACH = [[224, 134, 138], [255, 209, 200]];
  var RIB = "rgba(255,236,239,.9)", VEIN = "rgba(255,240,243,.5)", GROOVE = "rgba(158,58,90,.17)", RIM = "rgba(170,66,97,.42)";
  var BARK = { dark: "#94445C", mid: "#BB6C82", light: "#EBB4C0" };

  /* How leaves answer the mouse. reach: pixels around the cursor. push, most: radians. wind: radians for
     each pixel a second. stiff and drag: how fast a leaf swings back, and how soon it stops swinging. */
  var TOUCH = { reach: 150, push: 0.34, wind: 0.00034, most: 0.6, stiff: 62, drag: 6.4 };
  var calm = window.matchMedia("(prefers-reduced-motion: reduce)");

  /* ---------- small helpers ---------- */
  // The same numbers every time, so the tree looks the same on every visit.
  function dice(seed) {
    return function () { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  }
  function mix(from, to, k) { return from.map(function (value, i) { return value + (to[i] - value) * k; }); }
  function within(low, value, high) { return Math.max(low, Math.min(high, value)); }
  function css(color) { return "rgb(" + color.map(Math.round).join(",") + ")"; }
  // How much sun a surface gets that faces `angle` (radians): 0 is turned away, 1 is full sun.
  function sunOn(angle) { return 0.5 + 0.5 * (Math.cos(angle) * SUN.x + Math.sin(angle) * SUN.y); }

  /* ---------- one leaf, from its stalk at 0,0 to its tip at `length` on the x axis ---------- */
  function drawLeaf(pen, leaf, density) {
    var length = leaf.length, steps = Math.round(length / 1.4), teeth = length / 4.6;
    var dim = mix(ROSE[0], PEACH[0], leaf.warm), lit = mix(ROSE[1], PEACH[1], leaf.warm);
    function tone(sun) { return css(mix(dim, lit, Math.max(0, Math.min(1, sun)))); }

    function rib(k) { return { x: length * k, y: leaf.bend * k * k }; }
    // Half the width at `k`: narrow at the stalk, widest just before the middle, a long fine tip.
    function half(k) { return leaf.wide * 2.62 * Math.pow(k, 0.82) * Math.pow(1 - k, 1.12); }
    function edge(k, side, reach) {
      var tooth = (k * teeth) % 1; // small teeth that point to the tip
      var at = rib(k), wide = half(k) * leaf.open[side < 0 ? 0 : 1] * (reach || 1 + 0.05 * (tooth - 0.5));
      var slope = Math.atan2(2 * leaf.bend * k, length) + side * Math.PI / 2;
      return { x: at.x + Math.cos(slope) * wide, y: at.y + Math.sin(slope) * wide };
    }
    function trace(path, side, back) {
      for (var i = 0; i <= steps; i++) { var at = edge((back ? steps - i : i) / steps, side); path.lineTo(at.x, at.y); }
    }

    var outline = new Path2D();
    outline.moveTo(0, 0);
    trace(outline, -1, false);
    trace(outline, 1, true);
    outline.closePath();

    // A thin, close shadow lifts the leaf off the ones below it.
    pen.save();
    pen.shadowColor = "rgba(142,46,76,.36)";
    pen.shadowBlur = 4 * density;
    pen.shadowOffsetX = leaf.shadow.x * density;
    pen.shadowOffsetY = leaf.shadow.y * density;
    pen.fillStyle = tone(0.5);
    pen.fill(outline);
    pen.restore();

    [-1, 1].forEach(function (side) {
      // Each half faces its own way, so one catches the sun and the other lies in shade.
      var sun = sunOn(leaf.angle + side * Math.PI / 2), blade = new Path2D(), k;
      blade.moveTo(0, 0);
      trace(blade, side, false);
      for (k = 1; k >= 0; k -= 0.05) { var mid = rib(k); blade.lineTo(mid.x, mid.y); }
      blade.closePath();

      // Darker along the rib, a soft sheen in the middle of the half, and a little less light at the edge.
      var reach = leaf.wide * leaf.open[side < 0 ? 0 : 1], middle = rib(0.42);
      var shine = pen.createLinearGradient(middle.x, middle.y, middle.x - side * reach * 0.12, middle.y + side * reach);
      shine.addColorStop(0, tone(sun * 0.72));
      shine.addColorStop(0.5, tone(sun * 0.94 + 0.12));
      shine.addColorStop(1, tone(sun * 0.86 + 0.04));
      pen.fillStyle = shine;
      pen.fill(blade);

      // Side veins leave the rib at an angle and bend towards the tip; each lies in a fine groove.
      pen.lineCap = "round";
      var count = Math.round(length / 8.5);
      for (var i = 1; i < count; i++) {
        k = 0.05 + 0.88 * (i / count);
        var from = rib(k), over = edge(Math.min(0.98, k + 0.045), side, 0.6), to = edge(Math.min(0.99, k + 0.115), side, 0.95);
        [[GROOVE, 0.9], [VEIN, 0]].forEach(function (line) {
          pen.strokeStyle = line[0];
          pen.lineWidth = 0.72 - 0.38 * k;
          pen.beginPath();
          pen.moveTo(from.x + line[1], from.y);
          pen.quadraticCurveTo(over.x + line[1], over.y, to.x + line[1], to.y);
          pen.stroke();
        });
      }
    });

    pen.strokeStyle = RIM;
    pen.lineWidth = 0.55;
    pen.stroke(outline);

    // The rib: strong at the stalk, a hair at the tip, with a thin shade line along it.
    function ribLine(shift, thick, color) {
      pen.beginPath();
      for (var i = 0; i <= 40; i++) { var up = rib(i / 41); pen.lineTo(up.x, up.y + shift - thick * (1 - i / 40)); }
      for (i = 40; i >= 0; i--) { var down = rib(i / 41); pen.lineTo(down.x, down.y + shift + thick * (1 - i / 40) + 0.15); }
      pen.closePath();
      pen.fillStyle = color;
      pen.fill();
    }
    ribLine(1.1, 0.75, "rgba(150,54,84,.3)");
    ribLine(0, 0.95, RIB);
  }

  /* ---------- the wood: thick where it grows from, thin at the end, with a lit side and bark marks ---------- */
  function drawWood(pen, point, slope, thick, sunny, roll) {
    function width(k) { return thick * (1 - 0.8 * k) * (1 + 0.1 * Math.sin(k * 41)); }
    function along(side, reach, back) {
      for (var i = 0; i <= 80; i++) {
        var k = (back ? 80 - i : i) / 80, at = point(k), turn = slope(k) + Math.PI / 2, off = side * width(k) * reach;
        pen.lineTo(at.x + Math.cos(turn) * off, at.y + Math.sin(turn) * off);
      }
    }
    function strip(fromSide, fromReach, toSide, toReach, color) {
      pen.beginPath();
      along(fromSide, fromReach, false);
      along(toSide, toReach, true);
      pen.closePath();
      pen.fillStyle = color;
      pen.fill();
    }
    strip(-1, 0.5, 1, 0.5, BARK.mid);
    strip(-sunny, 0.5, -sunny, 0.12, BARK.dark);
    strip(sunny, 0.42, sunny, 0.2, BARK.light);

    pen.strokeStyle = "rgba(122,48,72,.55)";
    pen.lineCap = "round";
    for (var i = 0; i < 46; i++) { // peach bark has short marks across the branch
      var k = roll() * 0.9, at = point(k), turn = slope(k) + Math.PI / 2, off = (roll() - 0.5) * width(k) * 0.5, size = width(k) * (0.1 + roll() * 0.14);
      pen.lineWidth = 0.5 + roll() * 0.4;
      pen.beginPath();
      pen.moveTo(at.x + Math.cos(turn) * (off - size), at.y + Math.sin(turn) * (off - size));
      pen.lineTo(at.x + Math.cos(turn) * (off + size), at.y + Math.sin(turn) * (off + size));
      pen.stroke();
    }
  }

  /* ---------- a whole branch on its own canvas ---------- */
  function plan(item, roll) {
    var pad = item.leaf * 1.2 + 8, leaves = [];
    // A branch bends a little at every leaf, so it never looks like a ruler line.
    function point(k) {
      return { x: pad * 0.4 + item.length * k, y: pad + Math.max(0, -item.curve) + item.curve * k * k + item.leaf * 0.014 * Math.sin(k * item.leaves * 1.6) * (0.4 + k) };
    }
    function slope(k) { var a = point(k - 0.004), b = point(k + 0.004); return Math.atan2(b.y - a.y, b.x - a.x); }
    var facing = item.turn * Math.PI / 180;
    for (var i = 0; i < item.leaves; i++) {
      var k = 0.08 + 0.92 * (i / (item.leaves - 1)), side = i % 2 ? 1 : -1;
      var angle = slope(k) + (side * (28 + roll() * 34) * (1.12 - k * 0.75) + 9) * Math.PI / 180;
      var length = item.leaf * (0.72 + roll() * 0.42) * (1.08 - k * 0.3);
      var turned = 0.5 + roll() * 0.5; // leaves are never flat: one half is seen more from the side
      leaves.push({
        at: point(k), local: angle, angle: angle + facing, length: length,
        // Leaves hang: each one bends down, wherever it points.
        wide: length * (0.115 + roll() * 0.03), bend: length * (Math.cos(angle + facing) * (0.12 + roll() * 0.14) + (roll() - 0.5) * 0.1),
        open: roll() < 0.5 ? [1, turned] : [turned, 1], warm: roll(),
        shadow: { x: -SUN.x * 3.5, y: -SUN.y * 3.5 },
        bent: 0, speed: 0, give: 0.8 + (i * 7 % 5) * 0.1, picture: null // how it answers the mouse
      });
    }
    var across = facing + Math.PI / 2, sunny = sunOn(across) > 0.5 ? 1 : -1, scale = 1;

    function put(pen, leaf) {
      // Shadows ignore pen.rotate(), so their direction is turned back by the branch's own turn.
      var c = Math.cos(-facing), s = Math.sin(-facing), away = leaf.shadow;
      var stalk = leaf.length * 0.07;
      pen.save();
      pen.translate(leaf.at.x, leaf.at.y);
      pen.rotate(leaf.local);
      pen.strokeStyle = BARK.mid;
      pen.lineWidth = 2.2;
      pen.lineCap = "round";
      pen.beginPath();
      pen.moveTo(0, 0);
      pen.lineTo(stalk + 1, 0);
      pen.stroke();
      pen.translate(stalk, 0);
      drawLeaf(pen, Object.assign({}, leaf, { shadow: { x: away.x * c - away.y * s, y: away.x * s + away.y * c } }), scale);
      pen.restore();
    }

    // Some leaves lie behind the wood and some in front of it.
    function paint(pen, one) {
      leaves.forEach(function (leaf, i) { if (i % 3) one(leaf); });
      pen.setTransform(scale, 0, 0, scale, 0, 0);
      drawWood(pen, point, slope, Math.max(7, item.leaf * 0.066), sunny, dice(item.length + item.leaves));
      leaves.forEach(function (leaf, i) { if (i % 3 === 0) one(leaf); });
    }

    // A ready-made picture of one leaf, cut to its size, at the same sharpness as the branch.
    function cut(leaf) {
      var c = Math.cos(leaf.local), s = Math.sin(leaf.local), room = leaf.wide * 1.3 + 8, xs = [], ys = [];
      [-6, leaf.length * 1.07 + 6].forEach(function (x) {
        [Math.min(0, leaf.bend) - room, Math.max(0, leaf.bend) + room].forEach(function (y) {
          xs.push((leaf.at.x + x * c - y * s) * scale);
          ys.push((leaf.at.y + x * s + y * c) * scale);
        });
      });
      var picture = document.createElement("canvas"), pen = picture.getContext("2d");
      var x = Math.floor(Math.min.apply(null, xs)), y = Math.floor(Math.min.apply(null, ys));
      picture.width = Math.ceil(Math.max.apply(null, xs)) - x;
      picture.height = Math.ceil(Math.max.apply(null, ys)) - y;
      if (!pen) return null;
      pen.setTransform(scale, 0, 0, scale, -x, -y);
      put(pen, leaf);
      return { canvas: picture, x: x, y: y };
    }

    // The angle a leaf wants to have, in radians from its rest. `mouse` is in this branch's own units.
    function wish(leaf, mouse) {
      var c = Math.cos(leaf.local), s = Math.sin(leaf.local), dx = mouse.x - leaf.at.x, dy = mouse.y - leaf.at.y;
      var along = dx * c + dy * s, off = dy * c - dx * s; // the cursor seen from the leaf: how far along, and to which side
      var gap = Math.hypot(along - within(0, along, leaf.length), off) / mouse.reach;
      if (gap >= 1) return 0;
      var force = (1 - gap) * (1 - gap) * leaf.give, wind = mouse.windY * c - mouse.windX * s;
      return within(-TOUCH.most, force * (wind * TOUCH.wind * 3 - within(-1, off / 24, 1) * TOUCH.push * 1.5), TOUCH.most);
    }
    return {
      width: Math.round(item.length + pad * 1.6), height: Math.round(Math.abs(item.curve) + pad * 2), root: point(0),
      draw: function (canvas, fit, density) {
        canvas.width = Math.round(this.width * fit * density);
        canvas.height = Math.round(this.height * fit * density);
        scale = canvas.width / this.width;
        leaves.forEach(function (leaf) { leaf.picture = null; leaf.bent = leaf.speed = 0; });
        var pen = canvas.getContext("2d");
        if (!pen) return;
        pen.setTransform(scale, 0, 0, scale, 0, 0);
        paint(pen, function (leaf) { put(pen, leaf); });
      },
      ready: function () { leaves.forEach(function (leaf) { leaf.picture = cut(leaf); }); },
      // One moment of the leaves' answer to the mouse (null: it is gone). True while a leaf still moves.
      stir: function (canvas, mouse, seconds) {
        if (!leaves[0].picture) return false;
        var moving = false, changed = false;
        leaves.forEach(function (leaf) {
          var want = mouse ? wish(leaf, mouse) : 0, before = leaf.bent;
          leaf.speed += ((want - leaf.bent) * TOUCH.stiff * leaf.give - leaf.speed * TOUCH.drag) * seconds;
          leaf.bent += leaf.speed * seconds;
          // Held aside by a resting mouse, close is enough: the slow sway would keep it busy for ever.
          var close = want ? 0.02 : 0.0006, slow = want ? 0.03 : 0.004;
          if (Math.abs(want - leaf.bent) > close || Math.abs(leaf.speed) > slow) moving = true;
          else { leaf.speed = 0; if (!want) leaf.bent = 0; }
          if (leaf.bent !== before) changed = true;
        });
        if (!changed) return moving;
        var pen = canvas.getContext("2d");
        pen.setTransform(1, 0, 0, 1, 0, 0);
        pen.clearRect(0, 0, canvas.width, canvas.height);
        paint(pen, function (leaf) { // turned around the point where it grows from the branch
          var c = Math.cos(leaf.bent), s = Math.sin(leaf.bent), x = leaf.at.x * scale, y = leaf.at.y * scale;
          pen.setTransform(c, s, -s, c, x - c * x + s * y, y - s * x - c * y);
          pen.drawImage(leaf.picture.canvas, leaf.picture.x, leaf.picture.y);
        });
        return moving;
      }
    };
  }

  /* ---------- the page ---------- */
  function grow(host) {
    var roll = dice(7), drawnFit = 0, line = [], waiting = 0, resting = 0;
    var mouse = { x: 0, y: 0, windX: 0, windY: 0, here: false, known: false }, seen = { x: 0, y: 0 }, request = 0, last = 0;
    var later = window.requestIdleCallback
      ? function (job) { return window.requestIdleCallback(job, { timeout: 600 }); }
      : function (job) { return window.setTimeout(job, 30); };

    var branches = BRANCHES.map(function (item, index) {
      var branch = plan(item, roll), canvas = document.createElement("canvas"), style = canvas.style;
      canvas.className = "pc-tree__branch";
      style.left = item.x;
      style.top = item.y;
      style.setProperty("--w", branch.width + "px");
      style.setProperty("--h", branch.height + "px");
      style.setProperty("--root-x", branch.root.x.toFixed(1) + "px");
      style.setProperty("--root-y", branch.root.y.toFixed(1) + "px");
      style.setProperty("--turn", item.turn + "deg");
      style.setProperty("--by", item.by + "deg");
      style.setProperty("--shade", item.shade);
      style.animationDuration = item.sway + "s";
      style.animationDelay = -(index * 4.3 + 2) + "s";
      return {
        draw: function () {
          // At least 2 pixels per point: turned pictures stay crisp on ordinary screens too.
          branch.draw(canvas, drawnFit, Math.min(3, Math.max(2, window.devicePixelRatio || 1)));
          canvas.classList.add("is-drawn");
        },
        ready: branch.ready,
        canvas: canvas,
        stir: function (seconds) {
          if (!mouse.here) return branch.stir(canvas, null, seconds);
          // Where the cursor is on this branch, with the sway taken out again.
          var at = getComputedStyle(canvas), middle = at.transformOrigin.split(" ").map(parseFloat);
          var back = new DOMMatrix(at.transform).inverse(), size = canvas.offsetWidth / branch.width;
          var x = mouse.x - canvas.offsetLeft - middle[0], y = mouse.y - canvas.offsetTop - middle[1];
          return branch.stir(canvas, {
            x: (back.a * x + back.c * y + back.e + middle[0]) / size, y: (back.b * x + back.d * y + back.f + middle[1]) / size,
            windX: back.a * mouse.windX + back.c * mouse.windY, windY: back.b * mouse.windX + back.d * mouse.windY,
            reach: TOUCH.reach / size
          }, seconds);
        }
      };
    });

    // Small windows get a smaller tree, so it stays at the edges.
    function fit() { return Math.max(0.42, Math.min(1.25, host.clientHeight / 900, host.clientWidth / 900)); }
    function work() { // one small job at a time, whenever the page has nothing else to do
      waiting = 0;
      var job = line.shift();
      if (!job) return;
      job();
      waiting = later(work);
    }
    function queue(name) { branches.slice().reverse().forEach(function (branch) { line.push(branch[name]); }); } // the nearest first
    function redraw() {
      drawnFit = fit();
      line = [];
      queue("draw");
      if (mouse.known) queue("ready");
      if (!waiting) waiting = later(work);
    }
    function resized() {
      var now = fit();
      host.style.setProperty("--fit", now.toFixed(3));
      if (drawnFit && Math.abs(now / drawnFit - 1) < 0.08) return;
      window.clearTimeout(resting);
      resting = window.setTimeout(redraw, drawnFit ? 250 : 0);
    }

    /* The leaves and the mouse. This runs only while a leaf is moving. */
    function step(now) {
      var seconds = Math.min(0.033, Math.max(0.001, (now - last) / 1000)), ease = 1 - Math.exp(-14 * seconds);
      last = now;
      mouse.windX += ((mouse.x - seen.x) / seconds - mouse.windX) * ease;
      mouse.windY += ((mouse.y - seen.y) / seconds - mouse.windY) * ease;
      seen.x = mouse.x;
      seen.y = mouse.y;
      var moving = Math.abs(mouse.windX) + Math.abs(mouse.windY) > 4;
      branches.forEach(function (branch) { if (branch.stir(seconds)) moving = true; });
      request = moving ? requestAnimationFrame(step) : 0;
    }
    function wake() {
      if (request) return;
      last = performance.now();
      request = requestAnimationFrame(step);
    }
    function leave() { mouse.here = false; wake(); }
    function move(event) {
      if (event.pointerType !== "mouse" || calm.matches) return;
      mouse.x = event.clientX;
      mouse.y = event.clientY;
      if (!mouse.here) { seen.x = mouse.x; seen.y = mouse.y; mouse.windX = mouse.windY = 0; }
      mouse.here = true;
      if (!mouse.known) { // the first time: get the single leaves ready
        mouse.known = true;
        queue("ready");
        if (!waiting) waiting = later(work);
      }
      wake();
    }
    document.addEventListener("pointermove", move, { passive: true });
    document.documentElement.addEventListener("pointerleave", leave);
    calm.addEventListener("change", leave);

    var light = document.createElement("div"), grain = document.createElement("div");
    light.className = "pc-tree__light";
    grain.className = "pc-tree__grain";
    host.append(light);
    branches.forEach(function (branch) { host.append(branch.canvas); });
    host.append(grain);
    if (window.ResizeObserver) new ResizeObserver(resized).observe(host);
    resized();
  }

  document.querySelectorAll(".pc-backdrop").forEach(grow);
})();
