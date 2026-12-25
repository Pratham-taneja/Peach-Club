/* PeachClub Light-Mode Creator Dashboard
   Corbel / Fernly / Analytics Bento / Dub / REKKI / Lightdash patterns, all real /api/v1/me wiring intact. */
(function () {
  "use strict";

  var api = window.PeachApi;
  var PLATFORMS = { instagram: "Instagram", youtube: "YouTube" };
  var LANE_LABELS = {
    beauty: "Beauty", fashion: "Fashion", lifestyle: "Lifestyle", food: "Food",
    tech: "Tech", fitness: "Fitness", comedy: "Comedy", travel: "Travel"
  };
  var PANELS = ["off", "setup", "codes", "on", "ask"];
  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  var SLOTS = ["9 am", "12 pm", "3 pm", "6 pm", "9 pm"];

  var ALL_POSTS = [
    { id: "01", platform: "youtube", format: "Short", title: "Desk setup under ₹15,000 that actually lasts", views: "64.8K", viewsNum: 64800, likes: "4.9K", comments: "312", er: "6.8%", posted: "Dec 18", poster: "../assets/reels/01-DRepUdNEjJx.jpg", video: "../assets/reels/01-DRepUdNEjJx.mp4" },
    { id: "02", platform: "instagram", format: "Reel", title: "3 camera tricks I use in every brand shoot", views: "52.1K", viewsNum: 52100, likes: "4.2K", comments: "198", er: "5.9%", posted: "Dec 14", poster: "../assets/reels/02-DafWpWupwQH.jpg", video: "../assets/reels/02-DafWpWupwQH.mp4" },
    { id: "03", platform: "youtube", format: "Short", title: "One mic comparison nobody asked for", views: "38.4K", viewsNum: 38400, likes: "2.8K", comments: "145", er: "5.1%", posted: "Dec 10", poster: "../assets/reels/03-DciJdBjBvvd.jpg", video: "../assets/reels/03-DciJdBjBvvd.mp4" },
    { id: "04", platform: "instagram", format: "Reel", title: "Mumbai cafe edits in 60 seconds", views: "29.7K", viewsNum: 29700, likes: "2.3K", comments: "104", er: "4.7%", posted: "Dec 06", poster: "../assets/reels/04-Dbf3yJ6BI7u.jpg", video: "../assets/reels/04-Dbf3yJ6BI7u.mp4" },
    { id: "05", platform: "youtube", format: "Long", title: "Full creator travel kit breakdown (2026)", views: "21.2K", viewsNum: 21200, likes: "1.6K", comments: "188", er: "5.9%", posted: "Dec 02", poster: "../assets/reels/05-Da-m1MPJAhI.jpg", video: "../assets/reels/05-Da-m1MPJAhI.mp4" },
    { id: "06", platform: "youtube", format: "Short", title: "Lighting in a small bedroom without softboxes", views: "19.5K", viewsNum: 19500, likes: "1.4K", comments: "92", er: "4.8%", posted: "Nov 28", poster: "../assets/reels/06-DV0zYsvCnZf.jpg", video: "../assets/reels/06-DV0zYsvCnZf.mp4" },
    { id: "07", platform: "instagram", format: "Reel", title: "POV: shooting golden hour in Bandra", views: "27.4K", viewsNum: 27400, likes: "2.1K", comments: "86", er: "4.5%", posted: "Nov 24", poster: "../assets/reels/07-DPN19fyjxVw.jpg", video: "../assets/reels/07-DPN19fyjxVw.mp4" },
    { id: "08", platform: "instagram", format: "Reel", title: "What I actually carry to an ad shoot", views: "23.9K", viewsNum: 23900, likes: "1.9K", comments: "74", er: "4.3%", posted: "Nov 19", poster: "../assets/reels/08-DcTTrWzS0PF.jpg", video: "../assets/reels/08-DcTTrWzS0PF.mp4" }
  ];

  var PLATFORM_METRICS = {
    all: {
      lbl1: "Total Followers", val1: "190.2K", delta1: "+6.4%", sub1: "48.2K YT · 142.0K IG",
      tag2: "30 posts", val2: "34.6K", sub2: "Median 26.2K views",
      delta3: "+0.4 pt", val3: "5.4%", sub3: "By reach & views", ring: 0.54,
      lbl4: "Short-form Share", tag4: "68 / 32", val4: "68%", sub4: "41.2K vs 19.4K med", split: [0.68, 0.32],
      bars: [22, 34, 28, 42, 38, 52, 60],
      spark: [14, 22, 18, 28, 25, 34, 31],
      monthly: {
        2026: [24, 29, 31, 36, 33, 41, 44, 48, 45, 51, 56, 62],
        2025: [18, 21, 20, 26, 28, 30, 32, 35, 33, 38, 40, 44]
      },
      treemap: [
        { name: "Shorts", val: "164K", pct: "40%", cls: "pc-tm-block--lg" },
        { name: "Reels", val: "128K", pct: "31%", cls: "pc-tm-block--md" },
        { name: "Long-form", val: "82K", pct: "20%", cls: "pc-tm-block--sm1" },
        { name: "Carousels", val: "38K", pct: "9%", cls: "pc-tm-block--sm2" }
      ],
      cities: {
        weekly: [
          { name: "Mumbai", share: "26%", views: "24.8K", er: "5.8%" },
          { name: "Delhi NCR", share: "22%", views: "21.1K", er: "5.4%" },
          { name: "Bengaluru", share: "16%", views: "15.4K", er: "5.9%" },
          { name: "Pune", share: "9%", views: "8.6K", er: "4.9%" },
          { name: "Hyderabad", share: "7%", views: "6.7K", er: "5.1%" }
        ],
        monthly: [
          { name: "Mumbai", share: "26%", views: "108.7K", er: "5.7%" },
          { name: "Delhi NCR", share: "22%", views: "92.0K", er: "5.3%" },
          { name: "Bengaluru", share: "16%", views: "66.9K", er: "5.8%" },
          { name: "Pune", share: "9%", views: "37.6K", er: "4.8%" },
          { name: "Hyderabad", share: "7%", views: "29.3K", er: "5.0%" }
        ],
        yearly: [
          { name: "Mumbai", share: "26%", views: "1.24M", er: "5.5%" },
          { name: "Delhi NCR", share: "22%", views: "1.05M", er: "5.2%" },
          { name: "Bengaluru", share: "16%", views: "762K", er: "5.6%" },
          { name: "Pune", share: "9%", views: "429K", er: "4.7%" },
          { name: "Hyderabad", share: "7%", views: "334K", er: "4.9%" }
        ]
      }
    },
    youtube: {
      lbl1: "Subscribers", val1: "48.2K", delta1: "+8.1%", sub1: "Public channel verified",
      tag2: "15 videos", val2: "28.9K", sub2: "Median 22.4K views",
      delta3: "+0.7 pt", val3: "6.1%", sub3: "By views", ring: 0.61,
      lbl4: "Shorts Share", tag4: "72 / 28", val4: "72%", sub4: "36.4K vs 16.8K med", split: [0.72, 0.28],
      bars: [18, 25, 30, 28, 39, 44, 58],
      spark: [16, 19, 24, 21, 30, 28, 36],
      monthly: {
        2026: [11, 14, 15, 19, 18, 22, 24, 26, 23, 28, 31, 35],
        2025: [8, 10, 9, 12, 13, 14, 16, 18, 17, 20, 22, 24]
      },
      treemap: [
        { name: "Shorts", val: "164K", pct: "72%", cls: "pc-tm-block--lg" },
        { name: "Long-form", val: "54K", pct: "24%", cls: "pc-tm-block--md" },
        { name: "Live", val: "6K", pct: "3%", cls: "pc-tm-block--sm1" },
        { name: "Posts", val: "3K", pct: "1%", cls: "pc-tm-block--sm2" }
      ],
      cities: {
        weekly: [
          { name: "Delhi NCR", share: "24%", views: "11.2K", er: "6.3%" },
          { name: "Mumbai", share: "21%", views: "9.8K", er: "6.0%" },
          { name: "Bengaluru", share: "18%", views: "8.4K", er: "6.4%" },
          { name: "Pune", share: "10%", views: "4.7K", er: "5.4%" },
          { name: "Jaipur", share: "8%", views: "3.7K", er: "5.7%" }
        ],
        monthly: [
          { name: "Delhi NCR", share: "24%", views: "48.0K", er: "6.2%" },
          { name: "Mumbai", share: "21%", views: "42.0K", er: "5.9%" },
          { name: "Bengaluru", share: "18%", views: "36.0K", er: "6.3%" },
          { name: "Pune", share: "10%", views: "20.0K", er: "5.3%" },
          { name: "Jaipur", share: "8%", views: "16.0K", er: "5.6%" }
        ],
        yearly: [
          { name: "Delhi NCR", share: "24%", views: "542K", er: "6.0%" },
          { name: "Mumbai", share: "21%", views: "475K", er: "5.8%" },
          { name: "Bengaluru", share: "18%", views: "407K", er: "6.2%" },
          { name: "Pune", share: "10%", views: "226K", er: "5.1%" },
          { name: "Jaipur", share: "8%", views: "181K", er: "5.4%" }
        ]
      }
    },
    instagram: {
      lbl1: "Followers", val1: "142.0K", delta1: "+5.2%", sub1: "Professional account",
      tag2: "15 posts", val2: "40.3K", sub2: "Median 31.0K views",
      delta3: "+0.2 pt", val3: "4.9%", sub3: "By reach", ring: 0.49,
      lbl4: "Reels Share", tag4: "64 / 36", val4: "64%", sub4: "46.1K vs 18.2K med", split: [0.64, 0.36],
      bars: [28, 30, 35, 34, 42, 46, 52],
      spark: [20, 24, 22, 31, 29, 34, 38],
      monthly: {
        2026: [13, 15, 16, 17, 15, 19, 20, 22, 22, 23, 25, 27],
        2025: [10, 11, 11, 14, 15, 16, 16, 17, 16, 18, 18, 20]
      },
      treemap: [
        { name: "Reels", val: "128K", pct: "64%", cls: "pc-tm-block--lg" },
        { name: "Carousels", val: "42K", pct: "21%", cls: "pc-tm-block--md" },
        { name: "Stories", val: "20K", pct: "10%", cls: "pc-tm-block--sm1" },
        { name: "Static", val: "10K", pct: "5%", cls: "pc-tm-block--sm2" }
      ],
      cities: {
        weekly: [
          { name: "Mumbai", share: "30%", views: "15.0K", er: "5.2%" },
          { name: "Delhi NCR", share: "21%", views: "10.5K", er: "4.8%" },
          { name: "Bengaluru", share: "15%", views: "7.5K", er: "5.0%" },
          { name: "Chandigarh", share: "9%", views: "4.5K", er: "4.4%" },
          { name: "Ahmedabad", share: "7%", views: "3.5K", er: "4.5%" }
        ],
        monthly: [
          { name: "Mumbai", share: "30%", views: "66.0K", er: "5.1%" },
          { name: "Delhi NCR", share: "21%", views: "46.2K", er: "4.7%" },
          { name: "Bengaluru", share: "15%", views: "33.0K", er: "4.9%" },
          { name: "Chandigarh", share: "9%", views: "19.8K", er: "4.3%" },
          { name: "Ahmedabad", share: "7%", views: "15.4K", er: "4.4%" }
        ],
        yearly: [
          { name: "Mumbai", share: "30%", views: "720K", er: "5.0%" },
          { name: "Delhi NCR", share: "21%", views: "504K", er: "4.6%" },
          { name: "Bengaluru", share: "15%", views: "360K", er: "4.8%" },
          { name: "Chandigarh", share: "9%", views: "216K", er: "4.2%" },
          { name: "Ahmedabad", share: "7%", views: "168K", er: "4.3%" }
        ]
      }
    }
  };

  // [slot][day] -> intensity 0..4
  var HEATMAP_MATRIX = [
    [0, 1, 1, 0, 1, 2, 1],
    [1, 1, 2, 2, 2, 3, 2],
    [2, 2, 2, 2, 3, 3, 2],
    [3, 3, 3, 4, 4, 3, 3],
    [2, 3, 3, 3, 4, 4, 2]
  ];
  var HEAT_VIEWS = ["1.2K", "2.4K", "4.1K", "6.8K", "9.6K"];

  var me = null;
  var asking = "";
  var activePlatform = "all";
  var activeYear = "2026";
  var activeCityPeriod = "weekly";
  var activeFormatFilter = "all";
  var selectedBarIdx = 9; // Oct
  var pendingNotice = null;

  function el(id) { return document.getElementById(id); }
  function svgEl(tag, attrs) {
    var node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.keys(attrs || {}).forEach(function (k) { node.setAttribute(k, attrs[k]); });
    return node;
  }

  function formatLane(value) {
    var key = String(value || "").toLowerCase();
    return LANE_LABELS[key] || key.charAt(0).toUpperCase() + key.slice(1);
  }

  function formatSyncTime(iso) {
    if (!iso) return "Awaiting M6 sync";
    var date = new Date(iso);
    if (isNaN(date.getTime())) return "Awaiting M6 sync";
    return "Synced " + date.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  }

  function showStatus(text, tone, form) {
    var status = el("status");
    if (form) form.append(status);
    else if (!el("content").hidden) el("content").prepend(status);
    else status = el("loader-status");
    status.textContent = text;
    status.className = "pc-status" + (tone ? " is-" + tone : "");
    status.hidden = !text;
    if (text) status.scrollIntoView({ block: "nearest" });
  }

  function showError(error, form) {
    if (error.code === "not_authenticated") return api.go("/login/");
    showStatus(api.message(error.code), "error", form);
    if (error.code === "login_again") {
      var link = document.createElement("a");
      link.href = "/login/";
      link.textContent = "Log in again";
      el("status").append(" ", link);
    }
  }

  function run(container, promise) {
    var buttons = container.querySelectorAll("button");
    buttons.forEach(function (b) { b.disabled = true; });
    showStatus("");
    return promise.catch(function (error) {
      showError(error, container.tagName === "FORM" ? container : null);
    }).then(function () {
      buttons.forEach(function (b) { b.disabled = false; });
    });
  }

  function copyMorph(button, text) {
    navigator.clipboard.writeText(text).then(function () {
      button.classList.add("is-copied");
      setTimeout(function () { button.classList.remove("is-copied"); }, 1800);
    });
  }

  function copyPlain(button, text) {
    var label = button.textContent;
    navigator.clipboard.writeText(text).then(
      function () { button.textContent = "Copied"; },
      function () { button.textContent = "Select and copy"; }
    ).then(function () { setTimeout(function () { button.textContent = label; }, 1800); });
  }

  function createPlatformSvg(platform) {
    var svg = svgEl("svg", { width: "16", height: "16", viewBox: "0 0 24 24", fill: "none", "aria-hidden": "true" });
    if (platform === "instagram") {
      svg.append(
        svgEl("rect", { x: "3", y: "3", width: "18", height: "18", rx: "5.5", stroke: "#C63651", "stroke-width": "2" }),
        svgEl("circle", { cx: "12", cy: "12", r: "4", stroke: "#C63651", "stroke-width": "2" }),
        svgEl("circle", { cx: "17.2", cy: "6.8", r: "1.2", fill: "#C63651" })
      );
      return svg;
    }
    svg.append(
      svgEl("rect", { x: "2", y: "5", width: "20", height: "14", rx: "4.5", fill: "#FF0033" }),
      svgEl("path", { d: "M10 9.2L15.6 12L10 14.8V9.2Z", fill: "#FFFFFF" })
    );
    return svg;
  }

  /* ==================== NAVIGATION (FLOATING DOCK) ==================== */
  function switchView(name) {
    ["dashboard", "content", "kit", "account"].forEach(function (v) {
      el("view-" + v).hidden = v !== name;
    });
    document.querySelectorAll("[data-view]").forEach(function (btn) {
      btn.classList.toggle("is-active", btn.getAttribute("data-view") === name);
    });
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  document.querySelectorAll("[data-view]").forEach(function (btn) {
    btn.addEventListener("click", function () { switchView(btn.getAttribute("data-view")); });
  });

  el("open-kit-btn").addEventListener("click", function () { switchView("kit"); });
  el("see-all-content").addEventListener("click", function () { switchView("content"); });
  el("gauge-action-btn").addEventListener("click", function () { switchView("account"); });

  /* ==================== PLATFORM, YEAR, CITY SWITCHERS ==================== */
  el("plat-switch").querySelectorAll("[data-plat]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      activePlatform = btn.getAttribute("data-plat");
      el("plat-switch").querySelectorAll("[data-plat]").forEach(function (b) {
        var on = b === btn;
        b.classList.toggle("is-active", on);
        b.setAttribute("aria-selected", String(on));
      });
      renderDashboard();
    });
  });

  el("year-tabs").querySelectorAll("[data-year]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      activeYear = btn.getAttribute("data-year");
      el("year-tabs").querySelectorAll("[data-year]").forEach(function (b) {
        var on = b === btn;
        b.classList.toggle("is-active", on);
        b.setAttribute("aria-selected", String(on));
      });
      renderMonthlyBars();
    });
  });

  el("city-period-tabs").querySelectorAll("[data-period]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      activeCityPeriod = btn.getAttribute("data-period");
      el("city-period-tabs").querySelectorAll("[data-period]").forEach(function (b) {
        var on = b === btn;
        b.classList.toggle("is-active", on);
        b.setAttribute("aria-selected", String(on));
      });
      renderCityTable();
    });
  });

  /* ==================== RENDER KPI MICRO-VISUALS ==================== */
  function renderMicroVisuals(m) {
    // 1. Mini capsule bar array
    var bars = el("micro-bars");
    bars.textContent = "";
    var maxB = Math.max.apply(null, m.bars);
    m.bars.forEach(function (val, idx) {
      var h = Math.max(6, Math.round((val / maxB) * 34));
      bars.append(svgEl("rect", {
        x: String(idx * 12 + 2),
        y: String(38 - h),
        width: "7",
        height: String(h),
        rx: "3.5",
        fill: idx === m.bars.length - 1 ? "#C63651" : "#F2C3D4"
      }));
    });

    // 2. Inline sparkline
    var spark = el("micro-spark");
    spark.textContent = "";
    var maxS = Math.max.apply(null, m.spark);
    var minS = Math.min.apply(null, m.spark);
    var pts = m.spark.map(function (v, i) {
      var x = Math.round((i / (m.spark.length - 1)) * 78) + 3;
      var y = Math.round(34 - ((v - minS) / Math.max(1, maxS - minS)) * 26);
      return x + "," + y;
    });
    spark.append(
      svgEl("polyline", { points: pts.join(" "), fill: "none", stroke: "#C63651", "stroke-width": "2.2", "stroke-linecap": "round", "stroke-linejoin": "round" }),
      svgEl("circle", { cx: pts[pts.length - 1].split(",")[0], cy: pts[pts.length - 1].split(",")[1], r: "3.2", fill: "#C63651" })
    );

    // 3. Mini progress ring
    var ring = el("micro-ring");
    ring.textContent = "";
    var r = 16;
    var circ = 2 * Math.PI * r;
    ring.append(
      svgEl("circle", { cx: "22", cy: "22", r: String(r), fill: "none", stroke: "#F9E6EE", "stroke-width": "5" }),
      svgEl("circle", {
        cx: "22", cy: "22", r: String(r), fill: "none", stroke: "#C63651", "stroke-width": "5",
        "stroke-linecap": "round",
        "stroke-dasharray": circ.toFixed(1),
        "stroke-dashoffset": (circ * (1 - m.ring)).toFixed(1),
        transform: "rotate(-90 22 22)"
      })
    );

    // 4. Mini split bar array
    var split = el("micro-split");
    split.textContent = "";
    [0.62, 0.74, 0.68, 0.71, 0.64].forEach(function (ratio, i) {
      var x = i * 16 + 4;
      var hTop = Math.round(ratio * 32);
      var hBot = 32 - hTop - 2;
      split.append(
        svgEl("rect", { x: String(x), y: "3", width: "9", height: String(hTop), rx: "2.5", fill: "#C63651" }),
        svgEl("rect", { x: String(x), y: String(3 + hTop + 2), width: "9", height: String(Math.max(4, hBot)), rx: "2.5", fill: "#FA8877" })
      );
    });
  }

  /* ==================== MONTHLY BAR CHART (HATCHED FORECAST) ==================== */
  function renderMonthlyBars() {
    var m = PLATFORM_METRICS[activePlatform];
    var series = m.monthly[activeYear];
    var totalK = series.reduce(function (a, b) { return a + b; }, 0);
    var avg = totalK / series.length;
    el("bar-total").textContent = (totalK * 1000).toLocaleString();
    el("bar-selected-info").textContent =
      activeYear === "2026" ? "so far this year (Nov–Dec projected)" : "full year total";

    var svg = el("monthly-barchart");
    svg.textContent = "";

    var defs = svgEl("defs");
    var pat = svgEl("pattern", { id: "pc-hatch", width: "7", height: "7", patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" });
    pat.append(
      svgEl("rect", { width: "7", height: "7", fill: "#FFFFFF" }),
      svgEl("line", { x1: "0", y1: "0", x2: "0", y2: "7", stroke: "#F2C3D4", "stroke-width": "2.4" })
    );
    defs.append(pat);
    svg.append(defs);

    var maxV = Math.max.apply(null, series) * 1.15;
    var baseY = 186;
    var topY = 18;
    var plotH = baseY - topY;
    var avgY = baseY - (avg / maxV) * plotH;

    // Subtle horizontal gridlines
    [0, 0.5, 1].forEach(function (frac) {
      var gy = baseY - frac * plotH;
      svg.append(svgEl("line", { x1: "8", y1: gy.toFixed(1), x2: "652", y2: gy.toFixed(1), stroke: "#F9E6EE", "stroke-width": "1" }));
    });

    series.forEach(function (val, i) {
      var isProjected = activeYear === "2026" && i >= 10;
      var barW = 34;
      var step = 640 / 12;
      var x = 14 + i * step + (step - barW) / 2;
      var h = Math.max(10, (val / maxV) * plotH);
      var y = baseY - h;

      var g = svgEl("g", { class: "pc-bar-hit" + (i === selectedBarIdx ? " is-selected" : ""), tabindex: "0", role: "button", "aria-label": MONTHS[i] + " " + val + "K views" });
      var rect = svgEl("rect", {
        class: "pc-bar-shape",
        x: x.toFixed(1),
        y: y.toFixed(1),
        width: String(barW),
        height: h.toFixed(1),
        rx: "7",
        fill: isProjected ? "url(#pc-hatch)" : "#151113",
        stroke: isProjected ? "#E09BB5" : "none",
        "stroke-dasharray": isProjected ? "4 3" : "none",
        "stroke-width": isProjected ? "1.2" : "0"
      });
      var label = svgEl("text", { x: (x + barW / 2).toFixed(1), y: "206", "text-anchor": "middle", fill: "#8A6D77", "font-family": "JetBrains Mono, monospace", "font-size": "10.5" });
      label.textContent = MONTHS[i];
      g.append(rect, label);

      function select() {
        selectedBarIdx = i;
        svg.querySelectorAll(".pc-bar-hit").forEach(function (node, idx) {
          node.classList.toggle("is-selected", idx === i);
        });
        el("bar-selected-info").textContent =
          MONTHS[i] + " " + activeYear + " · " + val + "K views" + (isProjected ? " (projected)" : "");
      }
      g.addEventListener("click", select);
      g.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(); } });
      svg.append(g);
    });

    // Average benchmark dashed line
    svg.append(svgEl("line", { x1: "8", y1: avgY.toFixed(1), x2: "652", y2: avgY.toFixed(1), stroke: "#C63651", "stroke-width": "1.6", "stroke-dasharray": "5 4" }));
  }

  /* ==================== 180° CREATOR READINESS GAUGE ==================== */
  function renderGauge() {
    var activeCount = me.accounts.filter(function (a) { return a.status === "active"; }).length;
    var score = 40; // claimed handle
    if (me.lanes && me.lanes.length > 0) score += 15;
    score += Math.min(activeCount, 2) * 15;
    if (me.two_factor.enabled) score += 15;

    el("gauge-score").textContent = String(score);
    el("gauge-note").textContent = score >= 100
      ? "All set — both platforms linked and 2FA is active."
      : (activeCount < 2 ? "Link your second platform" : "Turn on 2FA") + " to reach 100 / 100.";
    el("gauge-action-btn").textContent = score >= 100 ? "View Account" : (activeCount < 2 ? "Connect platform" : "Enable 2FA");

    var svg = el("score-gauge");
    svg.textContent = "";
    var d = "M 24 116 A 96 96 0 0 1 216 116";
    var len = Math.PI * 96;
    svg.append(
      svgEl("path", { d: d, fill: "none", stroke: "#F9E6EE", "stroke-width": "18", "stroke-linecap": "round" }),
      svgEl("path", {
        d: d, fill: "none", stroke: "#C63651", "stroke-width": "18", "stroke-linecap": "round",
        class: "pc-gauge-arc",
        "stroke-dasharray": len.toFixed(1),
        "stroke-dashoffset": (len * (1 - score / 100)).toFixed(1)
      })
    );
  }

  /* ==================== TREEMAP & CITY TABLE ==================== */
  function renderTreemap() {
    var wrap = el("format-treemap");
    wrap.textContent = "";
    PLATFORM_METRICS[activePlatform].treemap.forEach(function (item) {
      var box = document.createElement("div");
      box.className = "pc-tm-block " + item.cls;
      var name = document.createElement("span");
      name.className = "pc-tm-name";
      name.textContent = item.name;
      var bottom = document.createElement("div");
      bottom.className = "pc-tm-bottom";
      var val = document.createElement("strong");
      val.className = "pc-tm-val";
      val.textContent = item.val;
      var pct = document.createElement("span");
      pct.className = "pc-tm-pct";
      pct.textContent = item.pct;
      bottom.append(val, pct);
      box.append(name, bottom);
      wrap.append(box);
    });
  }

  function renderCityTable() {
    var rows = PLATFORM_METRICS[activePlatform].cities[activeCityPeriod];
    el("city-col-views").textContent = activeCityPeriod.charAt(0).toUpperCase() + activeCityPeriod.slice(1) + " Views";
    var body = el("city-table-body");
    body.textContent = "";
    rows.forEach(function (r) {
      var tr = document.createElement("tr");
      [
        { txt: r.name, cls: "" },
        { txt: r.share, cls: "pc-num" },
        { txt: r.views, cls: "pc-num" },
        { txt: r.er, cls: "pc-num" }
      ].forEach(function (c) {
        var td = document.createElement("td");
        td.textContent = c.txt;
        if (c.cls) td.className = c.cls;
        tr.append(td);
      });
      body.append(tr);
    });
  }

  /* ==================== ACTIVITY HEATMAP ==================== */
  function renderHeatmap() {
    var grid = el("activity-heatmap");
    grid.textContent = "";
    var corner = document.createElement("span");
    grid.append(corner);
    DAYS.forEach(function (d) {
      var hd = document.createElement("span");
      hd.className = "pc-heat-day";
      hd.textContent = d;
      grid.append(hd);
    });
    HEATMAP_MATRIX.forEach(function (row, rIdx) {
      var sl = document.createElement("span");
      sl.className = "pc-heat-slot";
      sl.textContent = SLOTS[rIdx];
      grid.append(sl);
      row.forEach(function (lv, cIdx) {
        var cell = document.createElement("button");
        cell.type = "button";
        cell.className = "pc-heat-cell lv-" + lv;
        cell.setAttribute("aria-label", DAYS[cIdx] + " " + SLOTS[rIdx] + " — avg " + HEAT_VIEWS[lv] + " views");
        cell.addEventListener("mouseenter", function () {
          el("heat-summary").textContent = DAYS[cIdx] + " · " + SLOTS[rIdx] + " — avg " + HEAT_VIEWS[lv] + " views / post";
        });
        cell.addEventListener("focus", function () {
          el("heat-summary").textContent = DAYS[cIdx] + " · " + SLOTS[rIdx] + " — avg " + HEAT_VIEWS[lv] + " views / post";
        });
        grid.append(cell);
      });
    });
  }

  /* ==================== CONTENT TABLES ==================== */
  function renderPostRows(body, posts, includeComments) {
    body.textContent = "";
    if (!posts.length) {
      var emptyTr = document.createElement("tr");
      var emptyTd = document.createElement("td");
      emptyTd.colSpan = includeComments ? 7 : 6;
      emptyTd.className = "pc-muted";
      emptyTd.textContent = "No posts match your filter.";
      emptyTr.append(emptyTd);
      body.append(emptyTr);
      return;
    }
    posts.forEach(function (item) {
      var tr = document.createElement("tr");
      var postTd = document.createElement("td");
      var wrap = document.createElement("div");
      wrap.className = "pc-post-cell";
      var img = document.createElement("img");
      img.className = "pc-post-thumb";
      img.src = item.poster;
      img.alt = "";
      img.loading = "lazy";
      var ttl = document.createElement("span");
      ttl.className = "pc-post-title";
      ttl.textContent = item.title;
      wrap.append(img, ttl);
      postTd.append(wrap);

      var fmtTd = document.createElement("td");
      var badge = document.createElement("span");
      badge.className = "pc-fmt-badge";
      badge.textContent = (item.platform === "youtube" ? "YT " : "IG ") + item.format;
      fmtTd.append(badge);

      tr.append(postTd, fmtTd);
      [item.views, item.likes].forEach(function (v) {
        var td = document.createElement("td"); td.className = "pc-num"; td.textContent = v; tr.append(td);
      });
      if (includeComments) {
        var cTd = document.createElement("td"); cTd.className = "pc-num"; cTd.textContent = item.comments; tr.append(cTd);
      }
      var erTd = document.createElement("td"); erTd.className = "pc-num"; erTd.textContent = item.er; tr.append(erTd);
      var dtTd = document.createElement("td"); dtTd.textContent = item.posted; tr.append(dtTd);

      tr.addEventListener("click", function () { openModal(item); });
      body.append(tr);
    });
  }

  function filteredPosts() {
    var q = (el("post-search").value || "").trim().toLowerCase();
    return ALL_POSTS.filter(function (p) {
      if (activePlatform !== "all" && p.platform !== activePlatform) return false;
      if (activeFormatFilter !== "all" && p.format !== activeFormatFilter) return false;
      if (q && p.title.toLowerCase().indexOf(q) === -1) return false;
      return true;
    });
  }

  el("post-search").addEventListener("input", function () {
    renderPostRows(el("full-posts-body"), filteredPosts(), true);
  });

  el("format-filters").querySelectorAll("[data-fmt]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      activeFormatFilter = btn.getAttribute("data-fmt");
      el("format-filters").querySelectorAll("[data-fmt]").forEach(function (b) {
        b.classList.toggle("is-active", b === btn);
      });
      renderPostRows(el("full-posts-body"), filteredPosts(), true);
    });
  });

  /* ==================== DASHBOARD & MEDIA KIT RENDER ==================== */
  function renderDashboard() {
    var m = PLATFORM_METRICS[activePlatform];
    el("kpi-1-lbl").textContent = m.lbl1;
    el("kpi-1-val").textContent = m.val1;
    el("kpi-1-delta").textContent = m.delta1;
    el("kpi-1-sub").textContent = m.sub1;
    el("kpi-2-tag").textContent = m.tag2;
    el("kpi-2-val").textContent = m.val2;
    el("kpi-2-sub").textContent = m.sub2;
    el("kpi-3-delta").textContent = m.delta3;
    el("kpi-3-val").textContent = m.val3;
    el("kpi-3-sub").textContent = m.sub3;
    el("kpi-4-lbl").textContent = m.lbl4;
    el("kpi-4-tag").textContent = m.tag4;
    el("kpi-4-val").textContent = m.val4;
    el("kpi-4-sub").textContent = m.sub4;

    renderMicroVisuals(m);
    renderMonthlyBars();
    renderGauge();
    renderTreemap();
    renderCityTable();
    var platPosts = ALL_POSTS.filter(function (p) { return activePlatform === "all" || p.platform === activePlatform; });
    renderPostRows(el("dash-posts-body"), platPosts.slice(0, 4), false);
    renderPostRows(el("full-posts-body"), filteredPosts(), true);
  }

  function renderProfile() {
    var handle = me.handle;
    el("nav-handle").textContent = "@" + handle;
    el("profile-url").textContent = "peachclub.live/@" + handle;
    el("kit-url-label").textContent = "peachclub.live/@" + handle;
    el("kit-avatar").textContent = handle.charAt(0).toUpperCase();
    el("kit-name").textContent = "@" + handle;
    el("kit-sub").textContent = "peachclub.live/@" + handle;

    var activeCount = me.accounts.filter(function (a) { return a.status === "active"; }).length;
    el("dock-acc-badge").textContent = String(activeCount);
    el("dock-posts-badge").textContent = String(ALL_POSTS.length);

    renderLanes();
    showAccounts();
    renderHeatmap();
    renderDashboard();
    renderMediaKit();
    showPanel(me.two_factor.enabled ? "on" : "off");
  }

  function renderLanes() {
    var lanes = me.lanes || [];
    ["lanes-display", "kit-lanes"].forEach(function (id) {
      var node = el(id);
      node.textContent = "";
      lanes.forEach(function (lane) {
        var chip = document.createElement("span");
        chip.className = "pc-lane-chip";
        chip.textContent = formatLane(lane);
        node.append(chip);
      });
    });
  }

  function renderMediaKit() {
    var plats = el("kit-platforms");
    plats.textContent = "";
    me.accounts.forEach(function (acc) {
      if (acc.status !== "active") return;
      var chip = document.createElement("span");
      chip.className = "pc-plat-pill";
      chip.append(createPlatformSvg(acc.platform));
      var t = document.createElement("span");
      t.textContent = acc.username ? "@" + acc.username.replace(/^@/, "") : PLATFORMS[acc.platform];
      chip.append(t);
      plats.append(chip);
    });

    var stats = el("kit-stats");
    stats.textContent = "";
    [
      { lbl: "Total Followers", val: "190.2K" },
      { lbl: "Avg Views / Post", val: "34.6K" },
      { lbl: "Engagement Rate", val: "5.4%" },
      { lbl: "Tier-1 Cities", val: "64%" }
    ].forEach(function (s) {
      var box = document.createElement("div");
      box.className = "pc-kit-stat";
      var sp = document.createElement("span"); sp.textContent = s.lbl;
      var st = document.createElement("strong"); st.textContent = s.val;
      box.append(sp, st);
      stats.append(box);
    });

    var reels = el("kit-reels");
    reels.textContent = "";
    ALL_POSTS.slice(0, 4).forEach(function (item) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "pc-kit-reel";
      var img = document.createElement("img"); img.src = item.poster; img.alt = ""; img.loading = "lazy";
      var scrim = document.createElement("div"); scrim.className = "pc-kit-reel__scrim";
      var st = document.createElement("strong"); st.textContent = item.views + " · " + item.er + " ER";
      var sp = document.createElement("span"); sp.textContent = item.title;
      scrim.append(st, sp);
      btn.append(img, scrim);
      btn.addEventListener("click", function () { openModal(item); });
      reels.append(btn);
    });
  }

  function showAccounts() {
    var list = el("accounts");
    list.textContent = "";
    Object.keys(PLATFORMS).forEach(function (platform) {
      var mine = me.accounts.filter(function (a) { return a.platform === platform; });
      mine.forEach(function (a) {
        var ok = a.status === "active";
        addAccountRow(
          list, platform,
          a.username ? "@" + a.username.replace(/^@/, "") : (a.display_name || PLATFORMS[platform]),
          PLATFORMS[platform] + " · " + (ok ? formatSyncTime(a.last_synced_at) : "Needs reconnecting"),
          ok ? null : platform, "Reconnect"
        );
      });
      if (!mine.length) addAccountRow(list, platform, PLATFORMS[platform], "Not connected", platform, "Connect");
    });
  }

  function addAccountRow(list, platform, title, sub, connectPlatform, label) {
    var li = document.createElement("li"); li.className = "pc-acc-row";
    var left = document.createElement("div"); left.className = "pc-acc-left";
    var icon = document.createElement("span"); icon.className = "pc-acc-icon"; icon.append(createPlatformSvg(platform));
    var info = document.createElement("div");
    var nm = document.createElement("span"); nm.className = "pc-acc-name"; nm.textContent = title;
    var sb = document.createElement("span"); sb.className = "pc-acc-sub"; sb.textContent = sub;
    info.append(nm, sb); left.append(icon, info); li.append(left);
    if (connectPlatform) {
      var a = document.createElement("a");
      a.className = "pc-tool-btn pc-tool-btn--sm" + (label === "Reconnect" ? " pc-tool-btn--primary" : "");
      a.href = api.startUrl(connectPlatform, { mode: "connect" });
      a.textContent = label;
      li.append(a);
    } else {
      var badge = document.createElement("span"); badge.className = "pc-delta"; badge.textContent = "Connected"; li.append(badge);
    }
    list.append(li);
  }

  /* ==================== MODAL ==================== */
  function openModal(item) {
    el("vm-tag").textContent = (item.platform === "youtube" ? "YouTube " : "Instagram ") + item.format;
    el("vm-title").textContent = item.title;
    var v = el("vm-video");
    v.src = item.video; v.poster = item.poster;
    var m = el("vm-metrics"); m.textContent = "";
    [
      { l: "Views", v: item.views },
      { l: "Engagement", v: item.er },
      { l: "Likes", v: item.likes },
      { l: "Comments", v: item.comments }
    ].forEach(function (x) {
      var b = document.createElement("div"); b.className = "pc-vm-box";
      var sp = document.createElement("span"); sp.textContent = x.l;
      var st = document.createElement("strong"); st.textContent = x.v;
      b.append(sp, st); m.append(b);
    });
    el("video-modal").hidden = false;
    v.play().catch(function () {});
  }

  function closeModal() {
    el("video-modal").hidden = true;
    var v = el("vm-video"); v.pause(); v.removeAttribute("src");
  }

  el("vm-close").addEventListener("click", closeModal);
  document.querySelector("[data-close-modal]").addEventListener("click", closeModal);
  window.addEventListener("keydown", function (e) { if (e.key === "Escape" && !el("video-modal").hidden) closeModal(); });

  /* ==================== LANES DRAWER ==================== */
  function setLanesDrawer(open) {
    el("edit-lanes-btn").setAttribute("aria-expanded", String(open));
    el("edit-lanes-btn").hidden = open;
    el("lanes-drawer").classList.toggle("is-open", open);
    el("lanes-drawer").inert = !open;
  }

  function updateLanesCount() {
    var boxes = el("lanes-chips").querySelectorAll("input[type='checkbox']");
    var checked = el("lanes-chips").querySelectorAll("input[type='checkbox']:checked");
    el("lanes-count").textContent = checked.length + " / 3";
    boxes.forEach(function (b) { b.disabled = !b.checked && checked.length >= 3; });
  }

  el("lanes-chips").addEventListener("change", updateLanesCount);
  el("edit-lanes-btn").addEventListener("click", function () {
    var cur = (me.lanes || []).map(function (l) { return l.toLowerCase(); });
    el("lanes-chips").querySelectorAll("input[type='checkbox']").forEach(function (b) {
      b.checked = cur.indexOf(b.value.toLowerCase()) !== -1;
    });
    updateLanesCount();
    setLanesDrawer(true);
  });
  el("cancel-lanes-btn").addEventListener("click", function () { setLanesDrawer(false); showStatus(""); });

  el("lanes-form").addEventListener("submit", function (event) {
    event.preventDefault();
    var picked = [];
    el("lanes-chips").querySelectorAll("input[type='checkbox']:checked").forEach(function (b) { picked.push(b.value); });
    if (picked.length < 1 || picked.length > 3) return showStatus(api.message("invalid_lanes"), "error", el("lanes-form"));
    run(el("lanes-form"), api.patch("/me", { lanes: picked }).then(function (updated) {
      me = updated;
      setLanesDrawer(false);
      renderLanes();
      renderGauge();
      showStatus("Creator lanes updated.", "success");
    }));
  });

  /* ==================== LOAD & GENERAL ==================== */
  function load() {
    el("retry").hidden = true;
    el("loading").hidden = false;
    api.get("/me").then(
      function (data) {
        me = data;
        el("loader-card").hidden = true;
        el("content").hidden = false;
        el("plat-switch").hidden = false;
        el("bottom-dock").hidden = false;
        el("log-out").hidden = false;
        renderProfile();
        if (pendingNotice) { showStatus(pendingNotice.text, pendingNotice.tone); pendingNotice = null; }
      },
      function (error) {
        if (error.code === "not_authenticated") return api.go("/login/");
        el("loading").hidden = true;
        el("retry").hidden = false;
        showStatus(api.message(error.code), "error");
      }
    );
  }

  el("copy-link").addEventListener("click", function () { if (me) copyMorph(el("copy-link"), "https://peachclub.live/@" + me.handle); });
  el("kit-copy-btn").addEventListener("click", function () { if (me) copyPlain(el("kit-copy-btn"), "https://peachclub.live/@" + me.handle); });
  el("retry").addEventListener("click", function () { showStatus(""); load(); });
  el("log-out").addEventListener("click", function () {
    run(el("log-out").parentNode, api.post("/auth/logout").then(function () { api.go("/login/"); }));
  });
  window.addEventListener("pageshow", function (event) { if (event.persisted) window.location.reload(); });

  /* ==================== TWO-FACTOR AUTH ==================== */
  function showPanel(name) {
    PANELS.forEach(function (panel) { el("two-factor-" + panel).hidden = panel !== name; });
    var left = me.two_factor.recovery_codes_left;
    el("codes-left").textContent = left === 1 ? "1 recovery code left" : left + " recovery codes left";
    var badge = el("two-factor-badge");
    badge.textContent = me.two_factor.enabled ? "On · " + left + " left" : "Off";
    badge.className = "pc-delta" + (me.two_factor.enabled ? "" : " pc-delta--neutral");
  }

  function showCodes(codes) {
    var text = codes.join("\n") + "\n";
    el("codes").textContent = "";
    codes.forEach(function (code) { var li = document.createElement("li"); li.textContent = code; el("codes").append(li); });
    el("copy-codes").onclick = function () { copyPlain(el("copy-codes"), text); };
    el("download-codes").href = URL.createObjectURL(new Blob(["peach club. recovery codes\n\n" + text]));
    me.two_factor = { enabled: true, recovery_codes_left: codes.length };
    showPanel("codes");
    renderGauge();
  }

  el("turn-on").addEventListener("click", function () {
    run(el("two-factor-off"), api.post("/me/two-factor/setup").then(function (setup) {
      el("setup-key").textContent = setup.secret.match(/.{1,4}/g).join(" ");
      el("copy-key").onclick = function () { copyPlain(el("copy-key"), setup.secret); };
      el("open-app").href = setup.uri;
      el("setup-code").value = "";
      showPanel("setup");
    }));
  });

  el("two-factor-setup").addEventListener("submit", function (event) {
    event.preventDefault();
    var code = el("setup-code").value.trim();
    if (!code) return el("setup-code").focus();
    run(el("two-factor-setup"), api.post("/me/two-factor/confirm", { code: code }).then(function (answer) {
      el("setup-key").textContent = "";
      showCodes(answer.recovery_codes);
      showStatus("Two-factor authentication is on. Your other devices were logged out.", "success");
    }));
  });

  document.querySelectorAll("[data-ask]").forEach(function (button) {
    button.addEventListener("click", function () {
      asking = button.getAttribute("data-ask");
      var off = asking === "disable";
      el("ask-label").textContent = "Type a code from your app, or a recovery code, to " + (off ? "turn this off." : "replace your recovery codes.");
      el("ask-submit").textContent = off ? "Turn off" : "Get new codes";
      el("ask-code").value = "";
      showStatus(""); showPanel("ask"); el("ask-code").focus();
    });
  });

  el("two-factor-ask").addEventListener("submit", function (event) {
    event.preventDefault();
    var code = el("ask-code").value.trim();
    if (!code) return el("ask-code").focus();
    run(el("two-factor-ask"), api.post("/me/two-factor/" + asking, { code: code }).then(function (answer) {
      if (answer) return showCodes(answer.recovery_codes);
      me.two_factor = { enabled: false, recovery_codes_left: 0 };
      showPanel("off"); renderGauge();
      showStatus("Two-factor authentication is off.", "success");
    }));
  });

  document.querySelectorAll("[data-close]").forEach(function (button) {
    button.addEventListener("click", function () {
      el("codes").textContent = ""; showStatus("");
      showPanel(me.two_factor.enabled ? "on" : "off");
    });
  });

  var query = new URLSearchParams(window.location.search);
  if (query.get("error")) pendingNotice = { text: api.message(query.get("error")), tone: "error" };
  else if (query.get("new")) pendingNotice = { text: "Your handle is yours. Welcome to peach club.", tone: "success" };
  else if (query.get("notice") === "already_member") pendingNotice = { text: "You already have an account, so we logged you in.", tone: "success" };
  else if (Object.prototype.hasOwnProperty.call(PLATFORMS, query.get("connected"))) {
    pendingNotice = { text: PLATFORMS[query.get("connected")] + " is connected.", tone: "success" };
  }
  if (window.location.search) window.history.replaceState(null, "", window.location.pathname);
  load();
})();
