/* Draws the media kit from the API's answers. Only draws: app.js asks the API and decides what buttons do.
   Names and places come from the platforms, so everything is set as text, never as HTML. */
window.PeachKit = (function () {
  "use strict";

  var MISSING = "Not available yet";
  var NAMES = { instagram: "Instagram", youtube: "YouTube" };
  var GENDERS = [["female", "women"], ["male", "men"], ["other", "not specified"]];

  var short = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
  var percent = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 1 });
  var countries = window.Intl.DisplayNames ? new Intl.DisplayNames(["en"], { type: "region" }) : null;

  function make(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  /** Null means "we don't know", which must never look like zero. */
  function number(value) { return value === null || value === undefined ? MISSING : short.format(value); }
  function rate(value) { return value === null || value === undefined ? MISSING : percent.format(value); }

  function country(code) {
    try { return (countries && countries.of(code)) || code; } catch (error) { return code; } // "ZZ" and the like
  }

  function city(name) { return name.split(",")[0]; } // "Mumbai, Maharashtra"
  function age(range) { return range.replace("-", "\u2013"); }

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

  /* ---- Audience ----------------------------------------------------------------------------------------------- */

  /** Everyone who follows or watches; not only those who reacted lately ("engaged"). */
  function breakdown(audience, dimension) {
    var found = audience.filter(function (item) { return item.dimension === dimension && item.audience !== "engaged"; });
    return found.length ? found[0].data : [];
  }

  function top(rows, label) {
    return rows.slice(0, 3).map(function (row) {
      return (label ? label(row.key) : row.key) + " (" + Math.round(row.pct) + "%)";
    });
  }

  function genders(rows) {
    var share = {};
    rows.forEach(function (row) { share[row.key] = (share[row.key] || 0) + row.pct; });
    var wrap = make("div", "pc-kit-genders");
    var bar = make("div", "pc-kit-bar");
    var words = [];
    bar.setAttribute("aria-hidden", "true"); // the words below say the same
    GENDERS.forEach(function (gender) {
      if (!share[gender[0]]) return;
      var part = make("span", "is-" + gender[0]);
      part.style.flexGrow = share[gender[0]];
      bar.append(part);
      words.push(Math.round(share[gender[0]]) + "% " + gender[1]);
    });
    wrap.append(bar, make("p", "", words.join(", ")));
    return wrap;
  }

  /** Rows of [name, text or list of texts]. Empty ones are left out. */
  function facts(rows) {
    var list = make("dl", "pc-kit-facts");
    rows.forEach(function (row) {
      if (!row[1].length) return;
      var pair = make("div");
      var value = make("dd", row[1] === MISSING ? "is-missing" : "");
      [].concat(row[1]).forEach(function (part, i, all) { // each part stays on one line
        value.append(make("span", "", part + (i < all.length - 1 ? "," : "")), " ");
      });
      pair.append(make("dt", "", row[0]), value);
      list.append(pair);
    });
    return list;
  }

  /* ---- One account --------------------------------------------------------------------------------------------- */

  function stateText(account, slow) {
    var sync = account.sync;
    var last = sync.last_synced_at ? "Updated " + ago(sync.last_synced_at) + "." : "";
    if (sync.state === "needs_reconnect") {
      return "We can't read this account any more. Connect it again below, or its numbers will be erased.";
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

  function panel(account, audience, options) {
    var youtube = account.platform === "youtube";
    var numbers = account.numbers;
    var box = make("section", "pc-kit-kpi");
    var heading = make("h3", "", NAMES[account.platform]);
    heading.append(make("small", "", name(account)));
    box.append(heading);

    if (numbers) {
      var people = make("p", "pc-kit-people");
      var known = numbers.followers !== null;
      people.append(make("strong", known ? "pc-kit-kpi__val" : "is-missing", number(numbers.followers)));
      people.append(" " + (youtube ? "subscribers" : "followers"));
      box.append(people);
      box.append(facts([
        [youtube ? "Engagement by views" : "Engagement by followers",
          rate(youtube ? numbers.er_by_views : numbers.er_by_followers)],
        ["Average views", number(numbers.avg_views)],
        [youtube ? "Videos" : "Posts", number(numbers.content_count)]
      ]));
      if (numbers.sample_size) {
        box.append(make("p", "pc-kit-note", "Calculated by peach club. from " + (numbers.sample_size === 1
          ? "your last " + (youtube ? "video." : "post.")
          : "your last " + numbers.sample_size + (youtube ? " videos." : " posts."))));
      }
      box.append(audienceBlock(audience, youtube));
    }

    var foot = make("div", "pc-kit-foot");
    foot.append(make("p", "", stateText(account, options.slow)));
    var from = account.sync.can_update_at;
    if (from && new Date(from) <= Date.now()) {
      var button = make("button", "pc-plain-btn", "Update now");
      button.type = "button";
      button.setAttribute("aria-label", "Update " + NAMES[account.platform] + " now");
      button.addEventListener("click", function () { options.onUpdate(account, foot); });
      foot.append(button);
    } else if (from) {
      foot.append(make("p", "", "You can update again after " + clock(from) + "."));
    }
    box.append(foot);
    return box;
  }

  function audienceBlock(audience, youtube) {
    var block = make("div", "pc-kit-audience");
    block.append(make("h4", "", youtube ? "Your viewers" : "Your followers"));
    if (audience === undefined) return block.append(make("p", "", "Loading...")), block;
    if (!audience) return block.append(make("p", "", "We can't show this right now. Reload the page to try again.")), block;
    var rows = {
      gender: breakdown(audience, "gender"),
      age: breakdown(audience, "age"),
      country: breakdown(audience, "country"),
      city: breakdown(audience, "city")
    };
    if (rows.gender.length) block.append(genders(rows.gender));
    var list = facts([["Age", top(rows.age, age)], ["Countries", top(rows.country, country)], ["Cities", top(rows.city, city)]]);
    if (list.children.length) block.append(list);
    if (block.children.length === 1) block.append(make("p", "is-missing", MISSING));
    return block;
  }

  /* ---- The card ------------------------------------------------------------------------------------------------- */

  /** options: slow (stopped waiting), onUpdate(account, container). `audiences`: by account id; absent while loading, null if that failed. */
  function draw(container, me, accounts, audiences, options) {
    container.textContent = "";
    var head = make("div", "pc-kit-profile");
    var letter = make("div", "pc-kit-monogram", me.handle.charAt(0).toUpperCase());
    letter.setAttribute("aria-hidden", "true");
    var meta = make("div", "pc-kit-meta");
    var tags = make("div", "pc-kit-tags");
    me.lanes.forEach(function (lane) { tags.append(make("span", "pc-kit-tag", lane.charAt(0).toUpperCase() + lane.slice(1))); });
    meta.append(make("p", "pc-kit-name", "@" + me.handle), tags);
    head.append(letter, meta);

    var panels = make("div", "pc-kit-kpis" + (accounts.length === 1 ? " is-single" : ""));
    accounts.forEach(function (account) { panels.append(panel(account, audiences[account.id], options)); });
    container.append(head, panels);
    container.append(make("p", "pc-kit-note", "Only you can see this."));
  }

  return { draw: draw, name: name, platforms: NAMES };
})();
