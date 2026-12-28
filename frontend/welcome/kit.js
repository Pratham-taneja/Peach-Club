/* Draws the dashboard, the content list and the media kit from the API's answers. Only draws: app.js asks the API and
   decides what buttons do. Names, titles and places come from the platforms, so everything is set as text, never as
   HTML. Each function draws one account from that account's own answer, so platforms can't get mixed up. */
window.PeachKit = (function () {
  "use strict";

  var MISSING = "Not available yet";
  var NAMES = { instagram: "Instagram", youtube: "YouTube" };
  var FORMATS = { instagram: [["REELS", "Reels"], ["FEED", "Posts"]], youtube: [["long", "Videos"], ["shorts", "Shorts"]] };
  // The dashboard's lists: [title, format, what the empty list says]
  var LISTS = {
    instagram: [["Top Reels", "REELS", "No Reels among your recent posts."]],
    youtube: [
      ["Most viewed videos", "long", "No long videos among your recent uploads."],
      ["Top Shorts", "shorts", "No Shorts among your recent uploads."]
    ]
  };
  var GENDERS = { female: "Women", male: "Men", other: "Not specified" };
  var IN_A_LIST = 5;
  var MONTHS_SHOWN = 12;
  var DAY = 86400000;
  var RANGES = [[30, "30 days"], [90, "90 days"], [365, "12 months"]];

  var short = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
  var percent = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 1 });
  var countries = window.Intl.DisplayNames ? new Intl.DisplayNames(["en"], { type: "region" }) : null;
  var order = {}; // "views" or "newest", per list, so it survives a redraw

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function svg(tag, attributes, children) {
    var node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.keys(attributes).forEach(function (name) { node.setAttribute(name, attributes[name]); });
    (children || []).forEach(function (child) { node.append(child); });
    return node;
  }

  /** Null means "we don't know", which must never look like zero. */
  function known(value) { return value !== null && value !== undefined; }
  function number(value) { return known(value) ? short.format(value) : MISSING; }
  function rate(value) { return known(value) ? percent.format(value) : MISSING; }
  function plural(count, one, many) { return count + " " + (count === 1 ? one : many); }

  function country(code) {
    try { return (countries && countries.of(code)) || code; } catch (error) { return code; } // "ZZ" and the like
  }

  function city(name) { return name.split(",")[0]; } // "Mumbai, Maharashtra"
  function age(range) { return range.replace("-", "\u2013"); }
  function gender(key) { return GENDERS[key] || GENDERS.other; }

  /** "2026-12-01" is a whole month everywhere, so it is read and written in UTC. */
  function month(iso, style) {
    return new Date(iso).toLocaleDateString("en", { month: style || "short", year: style ? "numeric" : undefined, timeZone: "UTC" });
  }

  function ago(iso) {
    var minutes = Math.max(0, Math.round((Date.now() - new Date(iso)) / 60000));
    if (minutes < 2) return "just now";
    if (minutes < 60) return minutes + " minutes ago";
    if (minutes < 120) return "an hour ago";
    if (minutes < 48 * 60) return Math.floor(minutes / 60) + " hours ago";
    return Math.floor(minutes / 1440) + " days ago";
  }

  function clock(iso) {
    return new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  }

  function name(account) {
    if (account.username) return "@" + account.username.replace(/^@/, "");
    return account.display_name || NAMES[account.platform];
  }

  function lane(value) { return make("span", "pc-lane-chip", value.charAt(0).toUpperCase() + value.slice(1)); }

  function icon(platform) {
    var box = { width: 16, height: 16, viewBox: "0 0 24 24", fill: "none", "aria-hidden": "true" };
    if (platform === "youtube") {
      return svg("svg", box, [
        svg("rect", { x: 2, y: 5, width: 20, height: 14, rx: 4.5, fill: "#FF0033" }),
        svg("path", { d: "M10 9.2L15.6 12L10 14.8V9.2Z", fill: "#FFFFFF" })
      ]);
    }
    return svg("svg", box, [
      svg("rect", { x: 3, y: 3, width: 18, height: 18, rx: 5.5, stroke: "#C63651", "stroke-width": 2 }),
      svg("circle", { cx: 12, cy: 12, r: 4, stroke: "#C63651", "stroke-width": 2 }),
      svg("circle", { cx: 17.2, cy: 6.8, r: 1.2, fill: "#C63651" })
    ]);
  }

  function card(title, className, extra) {
    var box = make("article", "pc-card " + (className || "pc-stack"));
    var head = make("div", "pc-card__head");
    head.append(make("h2", "pc-card__title", title));
    if (extra) head.append(extra);
    box.append(head);
    return box;
  }

  function note(text) { return make("p", "pc-missing", text); }

  /** What to say instead of details that aren't there. */
  function pending(stats) {
    return stats === null ? "We can't show this right now. Reload the page to try again." : "Loading...";
  }

  /* ---- State of the numbers ------------------------------------------------------------------------------------- */

  function stateText(account, slow) {
    var sync = account.sync;
    var last = sync.last_synced_at ? "Updated " + ago(sync.last_synced_at) + "." : "";
    if (sync.state === "needs_reconnect") {
      return "We can't read this account any more. Connect it again under Account, or its numbers will be erased.";
    }
    if (sync.state === "first_sync") {
      return slow ? "This is taking longer than usual. We keep trying, so look again later."
        : "Collecting your numbers. This usually takes less than a minute.";
    }
    if (sync.state === "syncing") return slow ? last + " New numbers are on their way." : "Updating your numbers...";
    if (sync.state === "delayed") {
      return last ? last + " New numbers are late. We keep trying." : "We couldn't read your numbers yet. We keep trying.";
    }
    return last;
  }

  function drawSync(box, account, options) {
    box.textContent = "";
    box.append(make("span", "", stateText(account, options.slow)));
    var from = account.sync.can_update_at;
    if (from && new Date(from) <= Date.now()) {
      var button = make("button", "pc-tool-btn pc-tool-btn--sm", "Update now");
      button.type = "button";
      button.setAttribute("aria-label", "Update " + NAMES[account.platform] + " now");
      button.addEventListener("click", function () { options.onUpdate(account, box); });
      box.append(button);
    } else if (from) {
      box.append(make("span", "", "You can update again after " + clock(from) + "."));
    }
  }

  /** "From your last 15 videos." */
  function sample(account, stats) {
    if (!account) return "";
    var youtube = account.platform === "youtube";
    if (!stats) return pending(stats);
    if (!stats.posts.length) return youtube ? "No recent videos to show." : "No recent posts to show.";
    return "From your last " + (stats.posts.length === 1 ? "" : stats.posts.length + " ") +
      (youtube ? "video" : "post") + (stats.posts.length === 1 ? "" : "s") +
      ". New ones appear after " + (youtube ? "3 days." : "a day.");
  }

  /* ---- Dashboard ------------------------------------------------------------------------------------------------- */

  function kpi(label, value, under, drawing) {
    var box = make("article", "pc-card pc-kpi");
    var body = make("div", "pc-kpi__body");
    var text = make("div");
    text.append(make("strong", value === MISSING ? "pc-missing" : "pc-kpi__val", value));
    if (under) text.append(make("span", "pc-kpi__sub", under));
    body.append(text);
    if (drawing) body.append(drawing);
    box.append(make("span", "pc-kpi__label", label), body);
    return box;
  }

  function spark(posts) {
    var views = posts.filter(function (post) { return known(post.views); }).map(function (post) { return post.views; }).reverse();
    if (views.length < 3) return null;
    var most = Math.max.apply(null, views) || 1;
    var points = views.map(function (count, i) { return (3 + i / (views.length - 1) * 78).toFixed(1) + "," + (35 - count / most * 30).toFixed(1); });
    return svg("svg", { "class": "pc-micro-chart", viewBox: "0 0 84 40", "aria-hidden": "true" }, [
      svg("polyline", { points: points.join(" "), fill: "none", stroke: "#C63651", "stroke-width": 2.2, "stroke-linecap": "round", "stroke-linejoin": "round" })
    ]);
  }

  function kpis(account, stats) {
    var numbers = account.numbers;
    var youtube = account.platform === "youtube";
    var row = make("div", "pc-kpi-row");
    var from = numbers.sample_size ? "last " + plural(numbers.sample_size, youtube ? "video" : "post", youtube ? "videos" : "posts") : "";
    row.append(kpi(youtube ? "Subscribers" : "Followers", number(numbers.followers),
      known(numbers.content_count) ? numbers.content_count.toLocaleString("en") + (youtube ? " video" : " post") + (numbers.content_count === 1 ? "" : "s") : ""));
    row.append(kpi("Average views", number(numbers.avg_views), from, stats ? spark(stats.posts) : null));
    row.append(kpi("Engagement rate", rate(youtube ? numbers.er_by_views : numbers.er_by_followers),
      numbers.sample_size ? (youtube ? "by views, " : "by followers, ") + from : ""));
    if (youtube) {
      row.append(kpi("Lifetime views", stats ? number(stats.views.lifetime) : pending(stats), "whole channel"));
    } else {
      // Instagram has no lifetime total: the months we know, and since when.
      var months = stats ? stats.views.months : [];
      row.append(kpi("Views so far", !stats ? pending(stats) : months.length ? number(sum(months)) : MISSING,
        months.length ? "since " + month(months[0].month, "short") : ""));
    }
    return row;
  }

  function sum(months) { return months.reduce(function (total, item) { return total + item.views; }, 0); }

  function legend(kind, text) {
    var item = make("span", "pc-legend-item");
    var sign = make("i", "pc-sw pc-sw--" + kind);
    sign.setAttribute("aria-hidden", "true");
    item.append(sign, text);
    return item;
  }

  function monthly(stats) {
    var box = card("Monthly views", "pc-chart-card");
    if (!stats) return box.append(note(pending(stats))), box;
    var months = stats.views.months.slice(-MONTHS_SHOWN);
    if (!months.length) return box.append(note(MISSING)), box;
    var estimates = stats.views.estimates;
    var guessed = {};
    estimates.forEach(function (item) { guessed[item.month] = item; });
    var last = months[months.length - 1].month;
    var bars = months.map(function (item) {
      var guess = guessed[item.month];
      if (guess && guess.views <= item.views) guess = null; // the real views already passed it
      return { month: item.month, views: item.views, complete: item.complete, guess: guess };
    })
      .concat(estimates.filter(function (item) { return item.month > last; }).map(function (item) { return { month: item.month, views: null, guess: item }; }));
    var top = Math.max.apply(null, bars.map(function (bar) { return Math.max(bar.views || 0, bar.guess ? bar.guess.high : 0); })) || 1;

    var info = make("p", "pc-muted", "Pick a month to see its views.");
    info.setAttribute("aria-live", "polite");
    var chart = svg("svg", { "class": "pc-barchart", viewBox: "0 0 660 215", role: "group", "aria-label": "Views per month" });
    chart.append(svg("defs", {}, [svg("pattern", { id: "pc-hatch", width: 7, height: 7, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, [
      svg("rect", { width: 7, height: 7, fill: "#FFFFFF" }),
      svg("line", { x1: 0, y1: 0, x2: 0, y2: 7, stroke: "#E09BB5", "stroke-width": 2.4 })
    ])]));
    var step = 640 / Math.max(bars.length, 6);
    var width = Math.min(34, step * 0.65);
    function height(views) { return views / top * 160; }
    bars.forEach(function (bar, i) {
      var x = 10 + i * step + (step - width) / 2;
      var words = month(bar.month, "long") + ": " + [
        known(bar.views) ? bar.views.toLocaleString("en") + " views" + (bar.complete ? "" : " so far") : "",
        bar.guess ? "estimate " + number(bar.guess.views) + ", likely " + number(bar.guess.low) + " to " + number(bar.guess.high) : ""
      ].filter(Boolean).join(", ") + ".";
      var group = svg("g", { "class": "pc-bar-hit", tabindex: 0, role: "button", "aria-label": words });
      group.append(svg("rect", { x: 10 + i * step, y: 10, width: step, height: 200, fill: "transparent" }));
      if (bar.guess) {
        group.append(svg("rect", { x: x, y: 186 - height(bar.guess.views), width: width, height: Math.max(2, height(bar.guess.views)), rx: 5, fill: "url(#pc-hatch)", stroke: "#E09BB5", "stroke-dasharray": "4 3" }));
        group.append(svg("line", { x1: x + width / 2, x2: x + width / 2, y1: 186 - height(bar.guess.high), y2: 186 - height(bar.guess.low), stroke: "#8A6D77", "stroke-width": 1.6 }));
      }
      if (known(bar.views)) {
        group.append(svg("rect", { "class": "pc-bar-shape", x: x, y: 186 - height(bar.views), width: width, height: Math.max(2, height(bar.views)), rx: 5, fill: "#151113", "fill-opacity": bar.complete ? 1 : 0.55 }));
      }
      var label = svg("text", { "class": "pc-chart-text", x: x + width / 2, y: 206, "text-anchor": "middle" });
      label.textContent = month(bar.month);
      group.append(label);
      function pick() {
        chart.querySelectorAll(".is-selected").forEach(function (other) { other.classList.remove("is-selected"); });
        group.classList.add("is-selected");
        info.textContent = words;
      }
      group.addEventListener("click", pick);
      group.addEventListener("keydown", function (event) {
        if (event.key === "Enter" || event.key === " ") { event.preventDefault(); pick(); }
      });
      chart.append(group);
    });
    var wrap = make("div", "pc-barchart-wrap");
    wrap.append(chart);
    requestAnimationFrame(function () { wrap.scrollLeft = wrap.scrollWidth; }); // small screens: the newest months first
    var foot = make("div", "pc-chart-foot");
    foot.append(legend("solid", "Views"));
    if (estimates.length) foot.append(legend("hatch", "Estimate, with its likely range"));
    box.append(info, wrap, foot);
    if (estimates.length) {
      box.append(make("p", "pc-muted", "Estimates by peach club. from your past months" +
        (stats.views.estimate_basis === "trend" ? ", following their trend." : ": your recent average.")));
    } else if (months.filter(function (item) { return item.complete; }).length < 6) {
      box.append(make("p", "pc-muted", "Estimates appear once there are 6 full months in a row."));
    }
    return box;
  }

  function dayOf(iso, year) {
    return new Date(iso).toLocaleDateString("en", { day: "numeric", month: "short", year: year ? "numeric" : undefined, timeZone: "UTC" });
  }

  /** Followers per day, as a line. YouTube rounds its counts, so there the change is "about". */
  function growth(account, options) {
    var youtube = account.platform === "youtube";
    var people = youtube ? "subscribers" : "followers";
    var choices = make("div", "pc-seg-sm");
    var box = card(youtube ? "Subscriber growth" : "Follower growth", "pc-chart-card", choices);
    var body = make("div", "pc-stack");
    choices.setAttribute("role", "group");
    choices.setAttribute("aria-label", "Time to show");
    box.append(body);
    if (!options.history) return choices.remove(), body.append(note(pending(options.history))), box;
    var points = options.history.filter(function (point) { return known(point.followers); }).map(function (point) {
      return { time: Date.parse(point.day), day: point.day, count: point.followers };
    });
    if (!points.length) return choices.remove(), body.append(note("Your " + people.slice(0, -1) + " count is hidden, so there is nothing to show.")), box;
    if (points.length < 2) return choices.remove(), body.append(note("Your growth shows here from tomorrow. We count from the day you joined.")), box;

    var newest = points[points.length - 1].time;
    // A longer time is only worth a button if there is something older than the shorter one
    var ranges = RANGES.filter(function (range, i) { return i === 0 || newest - points[0].time > RANGES[i - 1][0] * DAY; });
    var chosen = options.days;
    function draw() {
      var most = Math.min(chosen, ranges[ranges.length - 1][0]);
      var part = points.filter(function (point) { return newest - point.time <= most * DAY; });
      if (part.length < 2) part = points.slice(-2);
      body.replaceChildren.apply(body, line(part, people, youtube));
      choices.querySelectorAll("button").forEach(function (button, i) {
        button.classList.toggle("is-active", ranges[i][0] === most);
        button.setAttribute("aria-pressed", String(ranges[i][0] === most));
      });
    }
    if (ranges.length < 2) choices.remove();
    ranges.forEach(function (range) {
      var button = make("button", "pc-seg-sm__btn", range[1]);
      button.type = "button";
      button.addEventListener("click", function () { chosen = range[0]; options.onDays(chosen); draw(); });
      choices.append(button);
    });
    draw();
    if (youtube) box.append(make("p", "pc-muted", "YouTube rounds these numbers, so the line moves in steps."));
    return box;
  }

  function line(points, people, rounded) {
    var first = points[0];
    var last = points[points.length - 1];
    var counts = points.map(function (point) { return point.count; });
    var low = Math.min.apply(null, counts);
    var high = Math.max.apply(null, counts);
    var change = last.count - first.count;
    var summary = (change ? (rounded ? "About " : "") + (change > 0 ? "+" : "\u2212") + Math.abs(change).toLocaleString("en") + " " + people : "No change") +
      " since " + dayOf(first.day, first.day.slice(0, 4) !== last.day.slice(0, 4)) + ".";
    function x(point) { return (point.time - first.time) / (last.time - first.time) * 100; }
    function y(point) { return high === low ? 50 : 92 - (point.count - low) / (high - low) * 84; }

    var info = make("p", "pc-growth__info", summary);
    var plot = make("div", "pc-growth");
    var cross = svg("line", { "class": "pc-growth__cross", x1: 0, x2: 0, y1: 0, y2: 100, "vector-effect": "non-scaling-stroke" });
    var dot = make("i", "pc-growth__dot");
    var drawing = svg("svg", { viewBox: "0 0 100 100", preserveAspectRatio: "none", "aria-hidden": "true" }, [cross, svg("polyline", {
      points: points.map(function (point) { return x(point).toFixed(2) + "," + y(point).toFixed(2); }).join(" "),
      fill: "none", stroke: "#C63651", "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round", "vector-effect": "non-scaling-stroke"
    })]);
    var at = points.length - 1;
    function words(point) { return dayOf(point.day, true) + ": " + point.count.toLocaleString("en") + " " + people + "."; }
    function pick(i, quiet) {
      at = i;
      cross.setAttribute("x1", x(points[i]));
      cross.setAttribute("x2", x(points[i]));
      dot.style.left = x(points[i]) + "%";
      dot.style.top = y(points[i]) + "%";
      plot.setAttribute("aria-valuenow", i);
      plot.setAttribute("aria-valuetext", words(points[i]));
      plot.classList.toggle("is-picked", !quiet);
      info.textContent = quiet ? summary : words(points[i]);
    }
    // One stop for the keyboard; the arrow keys go through the days
    [["tabindex", 0], ["role", "slider"], ["aria-label", "Day"], ["aria-valuemin", 0], ["aria-valuemax", at]].forEach(function (pair) { plot.setAttribute(pair[0], pair[1]); });
    plot.addEventListener("keydown", function (event) {
      var to = { ArrowLeft: at - 1, ArrowDown: at - 1, ArrowRight: at + 1, ArrowUp: at + 1, Home: 0, End: points.length - 1 }[event.key];
      if (to === undefined) return;
      event.preventDefault();
      pick(Math.max(0, Math.min(points.length - 1, to)));
    });
    ["pointermove", "pointerdown"].forEach(function (type) {
      plot.addEventListener(type, function (event) {
        var area = plot.getBoundingClientRect();
        var goal = (event.clientX - area.left) / area.width * 100;
        var nearest = 0;
        points.forEach(function (point, i) { if (Math.abs(x(point) - goal) < Math.abs(x(points[nearest]) - goal)) nearest = i; });
        pick(nearest);
      });
    });
    ["pointerleave", "blur"].forEach(function (type) { plot.addEventListener(type, function () { pick(points.length - 1, true); }); });
    plot.append(drawing, dot);
    pick(at, true);

    // The scale doesn't start at zero, so its ends are written next to it
    var scale = make("div", "pc-growth__scale");
    if (high === low) scale.append(make("span", "", number(low)));
    else scale.append(make("span", "", high.toLocaleString("en")), make("span", "", low.toLocaleString("en")));
    scale.classList.toggle("is-flat", high === low);
    var chart = make("div", "pc-growth-row");
    chart.append(scale, plot);
    var dates = make("div", "pc-growth__dates");
    dates.append(make("span", "", dayOf(first.day)), make("span", "", dayOf(last.day)));
    return [info, chart, dates];
  }

  function gauge(options) {
    var score = 0;
    options.readiness.forEach(function (item) { if (item.done) score += item.points; });
    var next = options.readiness.filter(function (item) { return !item.done; })[0];
    var box = card("Kit readiness", "pc-gauge-card");
    var arc = { d: "M 24 116 A 96 96 0 0 1 216 116", fill: "none", "stroke-width": 18, "stroke-linecap": "round" };
    var length = Math.PI * 96;
    var wrap = make("div", "pc-gauge-wrap");
    var center = make("div", "pc-gauge-center");
    center.append(make("strong", "pc-gauge-num", String(score)), make("span", "pc-gauge-of", "of 100"));
    wrap.append(svg("svg", { "class": "pc-gauge", viewBox: "0 0 240 132", "aria-hidden": "true" }, [
      svg("path", Object.assign({ stroke: "#F9E6EE" }, arc)),
      svg("path", Object.assign({ stroke: "#C63651", "stroke-dasharray": length, "stroke-dashoffset": length * (1 - score / 100) }, arc))
    ]), center);
    box.append(wrap, make("p", "pc-gauge-note", (score === 100 ? "Your kit is complete. " : "") +
      (next ? (score === 100 ? "You can also " : "Next: ") + next.todo.charAt(0).toLowerCase() + next.todo.slice(1) + "." : "")));
    if (next) {
      var button = make("button", "pc-tool-btn pc-tool-btn--full", next.todo);
      button.type = "button";
      button.addEventListener("click", function () { options.onReady(next); });
      box.append(button);
    }
    return box;
  }

  function shares(title, rows, label) {
    var group = make("div", "pc-group");
    var list = make("ul", "pc-rows-list");
    group.append(make("h3", "", title), list);
    rows.slice(0, 7).forEach(function (row) {
      var item = make("li", "pc-share");
      var bar = make("i");
      var part = make("b");
      part.style.width = Math.min(100, row.pct) + "%";
      bar.setAttribute("aria-hidden", "true");
      bar.append(part);
      item.append(make("span", "", label(row.key)), make("strong", "", percent.format(row.pct / 100)), bar);
      list.append(item);
    });
    return group;
  }

  /** Everyone who follows or watches; not only those who reacted lately ("engaged"). */
  function breakdown(stats, dimension) {
    var found = stats.audience.filter(function (item) { return item.dimension === dimension && item.audience !== "engaged"; });
    var rows = found.length ? found[0].data.slice() : [];
    if (dimension === "age") rows.sort(function (a, b) { return a.key < b.key ? -1 : 1; }); // youngest first
    return rows;
  }

  function audience(account, stats) {
    var youtube = account.platform === "youtube";
    var box = card(youtube ? "Your viewers, last 90 days" : "Your followers");
    if (!stats) return box.append(note(pending(stats))), box;
    var groups = make("div", "pc-groups");
    [["city", youtube ? "Views by city" : "Followers by city", city, 5], ["country", "Countries", country, 5], ["age", "Age", age], ["gender", "Gender", gender]]
      .forEach(function (kind) {
        var rows = breakdown(stats, kind[0]);
        if (rows.length) groups.append(shares(kind[1], kind[3] ? rows.slice(0, kind[3]) : rows, kind[2]));
      });
    box.append(groups.children.length ? groups
      : note(MISSING + ". " + NAMES[account.platform] + " shares this once your audience is large enough."));
    return box;
  }

  function byFormat(account) {
    var formats = FORMATS[account.platform].filter(function (kind) {
      var group = account.numbers.by_format[kind[0]];
      return group && known(group.avg_views);
    });
    var box = card("Average views by format");
    if (!formats.length) return box.append(note(MISSING)), box;
    var most = Math.max.apply(null, formats.map(function (kind) { return account.numbers.by_format[kind[0]].avg_views; })) || 1;
    var list = make("ul", "pc-rows-list");
    formats.forEach(function (kind) {
      var group = account.numbers.by_format[kind[0]];
      var item = make("li", "pc-share");
      var bar = make("i");
      var part = make("b");
      part.style.width = group.avg_views / most * 100 + "%";
      bar.setAttribute("aria-hidden", "true");
      bar.append(part);
      item.append(make("span", "", kind[1] + ", last " + group.sample_size), make("strong", "", number(group.avg_views)), bar);
      list.append(item);
    });
    return box.append(list), box;
  }

  /* ---- Posts ------------------------------------------------------------------------------------------------------- */

  /** A live broadcast has no length, so YouTube videos without a format count as long ones. */
  function formatOf(account, post) { return post.format || (account.platform === "youtube" ? "long" : "FEED"); }

  function only(account, stats, format) {
    return stats.posts.filter(function (post) { return format === "all" || formatOf(account, post) === format; });
  }

  function mostViewed(posts) {
    return posts.slice().sort(function (a, b) { return (known(b.views) ? b.views : -1) - (known(a.views) ? a.views : -1); });
  }

  function picture(post, wide) {
    var className = "pc-post-thumb" + (wide ? " is-wide" : "");
    var empty = make("span", className + " is-empty");
    empty.setAttribute("aria-hidden", "true");
    if (!post.image_url) return empty;
    var image = make("img", className);
    image.alt = "";
    image.loading = "lazy";
    image.referrerPolicy = "no-referrer";
    image.addEventListener("error", function () { image.replaceWith(empty); }); // Instagram's addresses run out
    image.src = post.image_url;
    return image;
  }

  function title(account, post) {
    var text = post.title || (account.platform === "youtube" ? "Untitled video" : "No caption");
    if (!post.url) return make("span", "pc-post-title", text);
    var wrap = make("span", "pc-post-title");
    var link = make("a", "", text);
    link.href = post.url; // checked by the API: https, on the platform's own site
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return wrap.append(link), wrap;
  }

  /** brief: on a phone only the post with its views, so nobody has to scroll sideways for them. */
  function table(account, posts, withFormat, brief) {
    var scroll = make("div", "pc-table-scroll");
    var node = make("table", "pc-table pc-table--posts" + (brief ? " is-short" : ""));
    var head = make("tr");
    var body = make("tbody");
    [["Post"], withFormat && ["Format"], ["Views", 1], ["Likes", 1], ["Comments", 1], ["Posted"]].filter(Boolean).forEach(function (column) {
      var cell = make("th", column[1] ? "pc-num" : "", column[0]);
      cell.scope = "col";
      head.append(cell);
    });
    posts.forEach(function (post) {
      var row = make("tr");
      var first = make("td");
      var cell = make("div", "pc-post-cell");
      var kind = formatOf(account, post);
      var about = make("div");
      about.append(title(account, post));
      if (brief && known(post.views)) about.append(make("span", "pc-post-views", number(post.views) + " views"));
      cell.append(picture(post, kind === "long"), about);
      first.append(cell);
      row.append(first);
      if (withFormat) {
        var badge = make("td");
        badge.append(make("span", "pc-fmt-badge", { REELS: "Reel", FEED: "Post", shorts: "Short", long: "Video" }[kind] || "Post"));
        row.append(badge);
      }
      [post.views, post.likes, post.comments].forEach(function (count) {
        var value = make("td", "pc-num", known(count) ? number(count) : "");
        if (!known(count)) {
          var dash = make("span", "", "\u2013");
          dash.setAttribute("aria-hidden", "true");
          value.append(dash, make("span", "pc-sr-only", MISSING));
        }
        row.append(value);
      });
      row.append(make("td", "", new Date(post.published_at).toLocaleDateString("en", { day: "numeric", month: "short", year: "numeric" })));
      body.append(row);
    });
    var top = make("thead");
    top.append(head);
    node.append(top, body);
    return scroll.append(node), scroll;
  }

  function ranked(account, stats, list) {
    var key = account.id + list[1];
    var choices = make("div", "pc-seg-sm");
    choices.setAttribute("role", "group");
    choices.setAttribute("aria-label", "Order of " + list[0]);
    var box = card(list[0], "pc-table-card", choices);
    var body = make("div");
    if (!stats) return choices.remove(), box.append(note(pending(stats))), box;
    var posts = only(account, stats, list[1]); // newest first
    if (!posts.length) return choices.remove(), box.append(note(list[2])), box;
    box.append(make("p", "pc-muted", sample(account, stats)), body);
    function draw() {
      var newest = order[key] === "newest";
      body.replaceChildren(table(account, (newest ? posts : mostViewed(posts)).slice(0, IN_A_LIST), false, true));
      choices.querySelectorAll("button").forEach(function (button, i) {
        button.classList.toggle("is-active", newest === (i === 1));
        button.setAttribute("aria-pressed", String(newest === (i === 1)));
      });
    }
    [["views", "Most viewed"], ["newest", "Newest"]].forEach(function (choice) {
      var button = make("button", "pc-seg-sm__btn", choice[1]);
      button.type = "button";
      button.addEventListener("click", function () { order[key] = choice[0]; draw(); });
      choices.append(button);
    });
    return draw(), box;
  }

  function drawPosts(container, account, stats, options) {
    if (!account) return container.replaceChildren(note("Connect Instagram or YouTube to see your posts here."));
    if (!account.numbers) return container.replaceChildren(note(stateText(account, false)));
    if (!stats) return container.replaceChildren(note(pending(stats)));
    var words = options.search.trim().toLowerCase();
    var found = only(account, stats, options.format).filter(function (post) { return (post.title || "").toLowerCase().indexOf(words) !== -1; });
    container.replaceChildren(found.length ? table(account, found, true) : note(stats.posts.length ? "Nothing matches." : "No recent posts to show."));
  }

  /** options: slow (stopped waiting), onUpdate(account, container), readiness, onReady(what is missing), history, days,
      onDays(days). `stats` and `history`: undefined while loading, null if that failed. */
  function dashboard(container, sync, account, stats, options) {
    if (!account) { // e.g. removed in another window
      sync.textContent = "";
      var empty = card("No account connected");
      empty.append(note("Connect Instagram or YouTube to see your numbers here."));
      return container.replaceChildren(empty, gauge(options));
    }
    drawSync(sync, account, options);
    if (!account.numbers) {
      var box = card("Your numbers");
      box.append(note(stateText(account, options.slow)));
      return container.replaceChildren(box, gauge(options));
    }
    var charts = make("div", "pc-grid-main");
    var people = make("div", "pc-grid-two");
    charts.append(monthly(stats), gauge(options));
    people.append(audience(account, stats), byFormat(account));
    container.replaceChildren.apply(container, [kpis(account, stats), charts, growth(account, options)].concat(
      LISTS[account.platform].map(function (list) { return ranked(account, stats, list); }), [people]));
  }

  /* ---- Media kit ----------------------------------------------------------------------------------------------------- */

  function sheet(container, me, accounts, statsOf, languageName) {
    var head = make("div", "pc-kit-id");
    var letter = make("div", "pc-kit-mono-avatar", me.handle.charAt(0).toUpperCase());
    var text = make("div");
    var lanes = make("div", "pc-kit-lanes");
    letter.setAttribute("aria-hidden", "true");
    me.lanes.forEach(function (value) { lanes.append(lane(value)); });
    text.append(make("h2", "pc-kit-name", "@" + me.handle), lanes);
    var profile = me.profile;
    var facts = [profile.city, profile.languages.map(languageName).join(", ")].filter(Boolean).join(". ");
    if (profile.style) text.append(make("p", "pc-kit-style", profile.style));
    if (facts) text.append(make("p", "pc-muted", facts));
    if (profile.topics.length) text.append(make("p", "pc-muted", "Topics: " + profile.topics.join(", ")));
    head.append(letter, text);
    container.replaceChildren.apply(container, [head].concat(profile.brand_work.length ? brandWork(profile.brand_work) : [], accounts.map(function (account) { return kitPart(account, statsOf(account)); })));
  }

  function brandWork(entries) {
    var part = make("section", "pc-kit-part");
    var list = make("ul", "pc-rows-list");
    entries.forEach(function (entry) {
      var item = make("li", "pc-kit-brand");
      var link = make("a", "", entry.brand);
      link.href = entry.url; // built by the API: https, on Instagram or YouTube
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      item.append(link, make("span", "pc-muted", String(entry.year)),
        make("span", "pc-delta" + (entry.checked ? "" : " pc-delta--neutral"), entry.checked ? "Checked" : "Not checked yet"));
      list.append(item);
    });
    part.append(make("h3", "", "Past brand work"), list);
    return part;
  }

  function kitPart(account, stats) {
    var youtube = account.platform === "youtube";
    var numbers = account.numbers;
    var part = make("section", "pc-kit-part");
    var heading = make("h3");
    heading.append(icon(account.platform), NAMES[account.platform] + " " + name(account));
    if (account.status === "active") heading.append(make("span", "pc-delta", NAMES[account.platform] + " connected"));
    part.append(heading);
    if (!numbers) return part.append(note(stateText(account, false))), part;
    var row = make("div", "pc-kit-stats");
    var cities = stats ? breakdown(stats, "city") : [];
    [
      [youtube ? "Subscribers" : "Followers", number(numbers.followers)],
      ["Average views", number(numbers.avg_views)],
      [youtube ? "Engagement by views" : "Engagement by followers", rate(youtube ? numbers.er_by_views : numbers.er_by_followers)],
      ["Top city", cities.length ? city(cities[0].key) : stats ? MISSING : pending(stats)]
    ].forEach(function (fact) {
      var box = make("div", "pc-kit-stat");
      box.append(make("span", "", fact[0]), make("strong", fact[1] === MISSING ? "pc-missing" : "", fact[1]));
      row.append(box);
    });
    part.append(row);
    var best = stats ? mostViewed(stats.posts).slice(0, 3) : [];
    if (best.length) part.append(table(account, best, true, true));
    return part;
  }

  return {
    dashboard: dashboard, posts: drawPosts, sheet: sheet, sample: sample, icon: icon, lane: lane, name: name, platforms: NAMES,
    formats: function (platform) { return FORMATS[platform]; }
  };
})();
