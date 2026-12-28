/* The logged-in creator's page: dashboard, content, media kit, connected accounts, two-factor authentication, leaving.
   kit.js draws, profile.js holds the profile form; this file asks the API and decides what buttons do. */
(function () {
  "use strict";

  var api = window.PeachApi;
  var kit = window.PeachKit;
  var profileForm = window.PeachProfile;
  var PLATFORMS = kit.platforms;
  // Where creators remove an app themselves, for when a platform doesn't let us do it.
  var SETTINGS = {
    instagram: "https://business.facebook.com/settings",
    youtube: "https://security.google.com/settings/security/permissions"
  };
  var WAITS = [3, 6, 12, 20, 20, 20, 20, 20]; // seconds between looks at numbers that are on their way: 2 minutes
  var PANELS = ["off", "setup", "codes", "on", "ask"];
  var me = null;
  var asking = ""; // "disable" or "recovery-codes"
  var accounts = null; // with their numbers; null until they arrive
  var details = {}; // by account id: {asOf, stats}: audience, posts and views. Never mixed: each account has its own
  var histories = {}; // by account id: {asOf, points}: followers per day
  var days = 90; // of the growth chart
  var welcome = false; // just signed up: the profile form is on the dashboard
  var shown = null; // id of the account the dashboard and the content list show
  var view = "dashboard";
  var format = "all";
  var slow = false; // stopped waiting for numbers that are on their way
  var drawn = {}; // what each part of the page was last drawn from
  var leaving = null; // the account being disconnected
  var opener = null; // the button that asked for it
  var timer = 0;
  var round = 0; // of looking at the numbers: answers from an earlier round are out of date
  var loading = {}; // details on their way, by account id
  var loadingHistory = {};

  function el(id) { return document.getElementById(id); }

  /** At the top of the page, or at the end of the form it belongs to. */
  function showStatus(text, tone, form) {
    if (form) form.append(el("status"));
    else document.querySelector(".pc-shell").prepend(el("status"));
    el("status").textContent = text;
    el("status").className = "pc-status" + (tone ? " is-" + tone : "");
    el("status").hidden = !text;
    if (text) el("status").scrollIntoView({ block: "nearest" });
  }

  function showError(error, form) {
    if (error.code === "not_authenticated") return api.go("/login/");
    showStatus(error.text || api.message(error.code), "error", form);
    if (error.code === "login_again") addLoginLink();
  }

  function addLoginLink() {
    var link = document.createElement("a");
    link.href = "/login/";
    link.textContent = "Log in again";
    el("status").append(" ", link);
  }

  /** Buttons are off while a request runs, so nothing is sent twice. */
  function run(container, promise) {
    var buttons = container.querySelectorAll("button:enabled"); // others are off for a reason of their own
    buttons.forEach(function (button) { button.disabled = true; });
    showStatus("");
    return promise.catch(function (error) {
      showError(error, container.tagName === "FORM" ? container : null);
    }).then(function () {
      buttons.forEach(function (button) { button.disabled = false; });
    });
  }

  function copy(button, text) {
    var label = button.dataset.label = button.dataset.label || button.textContent; // not "Copied", on a second click
    var copied = navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject(); // some in-app browsers
    copied.then(
      function () { button.textContent = "Copied"; },
      function () { button.textContent = "Select and copy it"; }
    ).then(function () {
      setTimeout(function () { button.textContent = label; }, 2000);
    });
  }

  /** Nothing secret stays in the page once it isn't needed: the next person at this computer could find it. */
  function forgetSecrets() {
    ["setup-key", "codes"].forEach(function (id) { el(id).textContent = ""; });
    ["setup-code", "ask-code", "disconnect-code", "delete-code"].forEach(function (id) { el(id).value = ""; });
    ["copy-key", "copy-codes"].forEach(function (id) { el(id).onclick = null; });
    URL.revokeObjectURL(el("download-codes").href);
    ["open-app", "download-codes"].forEach(function (id) { el(id).removeAttribute("href"); });
  }

  /* ---- Page ------------------------------------------------------------------------------------------------- */

  function load() {
    el("retry").hidden = true;
    el("loading").hidden = false;
    api.get("/me").then(
      function (data) {
        me = data;
        el("loader").hidden = true;
        el("content").hidden = false;
        el("dock").hidden = false;
        el("log-out").hidden = false;
        el("nav-handle").textContent = "@" + me.handle;
        profileForm.fill(me.profile);
        placeProfile();
        showLanes();
        showAccounts();
        loadKit();
        showPanel(me.two_factor.enabled ? "on" : "off");
      },
      function (error) {
        if (error.code === "not_authenticated") return api.go("/login/");
        el("loading").hidden = true;
        el("retry").hidden = false;
        showStatus(api.message(error.code), "error");
      }
    );
  }

  /* ---- Views and the account switch --------------------------------------------------------------------------------- */

  function openView(name) {
    view = name;
    ["dashboard", "content", "kit", "account"].forEach(function (other) { el("view-" + other).hidden = other !== name; });
    document.querySelectorAll("[data-view]").forEach(function (button) {
      var on = button.getAttribute("data-view") === name;
      button.classList.toggle("is-active", on);
      if (on) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    });
    placeProfile();
    drawSwitch();
    window.scrollTo(0, 0);
  }

  document.querySelectorAll("[data-view]").forEach(function (button) {
    button.addEventListener("click", function () {
      showStatus(""); // it was about the view they leave
      openView(button.getAttribute("data-view"));
    });
  });

  function current() {
    return (accounts || []).filter(function (account) { return account.id === shown; })[0] || null;
  }

  /** A filter or search for one account means nothing for another. */
  function show(id) {
    shown = id;
    format = "all";
    el("post-search").value = "";
  }

  /** Whether a part of the page has to be drawn again. Drawing it for nothing would lose the reader's place in it. */
  function changed(part, what) {
    var key = JSON.stringify(what);
    if (drawn[part] === key) return false;
    drawn[part] = key;
    return true;
  }

  /** Only with something to choose, and only where one account is shown at a time. */
  function drawSwitch() {
    var box = el("switch");
    box.hidden = !accounts || accounts.length < 2 || (view !== "dashboard" && view !== "content");
    if (!changed("switch", [shown, accounts])) return;
    box.textContent = "";
    (accounts || []).forEach(function (account) {
      var twins = accounts.filter(function (other) { return other.platform === account.platform; }).length > 1;
      var button = document.createElement("button");
      button.type = "button";
      button.className = "pc-plat-switch__btn" + (account.id === shown ? " is-active" : "");
      button.textContent = twins ? kit.name(account) : PLATFORMS[account.platform];
      button.setAttribute("aria-pressed", String(account.id === shown));
      button.addEventListener("click", function () {
        show(account.id);
        draw();
        loadHistory();
        box.querySelector(".is-active").focus();
      });
      box.append(button);
    });
  }

  /* ---- Numbers ------------------------------------------------------------------------------------------------------ */

  function stopLooking() {
    clearTimeout(timer);
    round += 1;
  }

  function loadKit() {
    stopLooking();
    return look(0);
  }

  function onItsWay(account) { return account.sync.state === "first_sync" || account.sync.state === "syncing"; }

  /** Ask for the numbers, and again a few times while a sync is running. */
  function look(times) {
    var mine = round;
    return api.get("/me/social-accounts").then(function (answer) {
      if (mine !== round) return;
      accounts = answer.accounts;
      var waiting = accounts.some(onItsWay);
      if (waiting && times < WAITS.length) {
        timer = setTimeout(function () { look(times + 1); }, WAITS[times] * 1000);
      }
      slow = waiting && times >= WAITS.length;
      if (!current()) show(accounts.length ? accounts[0].id : null);
      draw();
      showAccounts();
      accounts.forEach(loadDetails);
      loadHistory();
    }, function (error) {
      if (mine !== round) return;
      if (error.code === "not_authenticated") return api.go("/login/");
      if (accounts) return; // what is on the screen is still right
      var again = document.createElement("button");
      again.type = "button";
      again.className = "pc-tool-btn";
      again.textContent = "Try again";
      again.addEventListener("click", loadKit);
      var text = document.createElement("p");
      text.textContent = "We can't show your numbers right now. " + api.message(error.code);
      delete drawn.dashboard;
      el("dashboard").replaceChildren(text, again);
    });
  }

  function statsOf(account) {
    var known = details[account.id];
    return known && known.stats; // undefined while loading, null if that failed
  }

  function draw() {
    if (!el("content") || !accounts) return; // the account was just deleted, or nothing has arrived yet
    drawSwitch();
    var account = current();
    var options = {
      slow: slow, onUpdate: updateNow, readiness: readiness(), onReady: improve, history: account && historyOf(account),
      days: days, onDays: function (choice) { days = choice; }
    };
    if (changed("dashboard", [account, account && String(statsOf(account)), account && details[account.id], slow, options.readiness,
      account && String(options.history), options.history])) {
      kit.dashboard(el("dashboard"), el("sync"), account, account && statsOf(account), options);
    }
    drawPosts();
    kit.sheet(el("kit"), me, accounts, statsOf, profileForm.languageName);
  }

  /** What makes a kit complete: what is missing, how much it counts, and the card where the creator can add it. A second
      platform counts nothing, because not everyone has one. */
  function readiness() {
    var platforms = {};
    accounts.forEach(function (account) { if (account.status === "active") platforms[account.platform] = true; });
    var count = Object.keys(platforms).length;
    var profile = me.profile;
    return [
      { done: true, points: 25 }, // the handle
      { done: me.lanes.length > 0, points: 15, todo: "Choose your lanes", at: "lanes-card" },
      { done: count > 0, points: 25, todo: "Connect an account", at: "accounts-card" }
    ].concat([profile.city, profile.languages.length, profile.topics.length, profile.style].map(function (filled) {
      return { done: Boolean(filled), points: 5, todo: "Complete your profile", at: "profile-card" };
    }), [
      { done: me.two_factor.enabled, points: 15, todo: "Turn on two-factor authentication", at: "two-factor" },
      { done: count > 1, points: 0, todo: "Connect your second platform", at: "accounts-card" }
    ]);
  }

  function improve(item) {
    showStatus("");
    if (item.at !== "profile-card" || !welcome) openView("account"); // after sign-up the profile is on the dashboard
    el(item.at).scrollIntoView({ block: "start" });
    el(item.at).tabIndex = -1;
    el(item.at).focus({ preventScroll: true });
  }

  function drawPosts() {
    var account = current();
    var stats = account && statsOf(account);
    if (!changed("posts", [account, String(stats), stats, format, el("post-search").value])) return;
    var choices = account ? kit.formats(account.platform) : [];
    el("content-sub").textContent = kit.sample(account, stats);
    el("formats").textContent = "";
    [["all", "All"]].concat(choices).forEach(function (choice) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "pc-fpill" + (choice[0] === format ? " is-active" : "");
      button.textContent = choice[1];
      button.setAttribute("aria-pressed", String(choice[0] === format));
      button.addEventListener("click", function () {
        format = choice[0];
        drawPosts();
        el("formats").querySelector(".is-active").focus();
      });
      el("formats").append(button);
    });
    kit.posts(el("posts"), account, stats, { format: format, search: el("post-search").value });
  }

  el("post-search").addEventListener("input", drawPosts);

  function loadDetails(account) {
    var known = details[account.id];
    var asOf = account.numbers && account.numbers.as_of;
    if (!account.numbers || loading[account.id] || (known && known.asOf === asOf)) return;
    loading[account.id] = true;
    api.get("/me/social-accounts/" + account.id + "/stats").then(function (stats) {
      return { asOf: asOf, stats: stats };
    }, function (error) {
      if (error.code === "not_authenticated") api.go("/login/");
      return known || { asOf: null, stats: null }; // tried again at the next look
    }).then(function (answer) {
      delete loading[account.id];
      var now = (accounts || []).filter(function (other) { return other.id === account.id; })[0];
      if (!now) return; // disconnected meanwhile
      details[account.id] = answer;
      draw();
      if (answer.asOf === asOf && now.numbers && now.numbers.as_of !== asOf) loadDetails(now); // newer ones came meanwhile
    });
  }

  function historyOf(account) {
    var known = histories[account.id];
    return known && known.points; // undefined while loading, null if that failed
  }

  /** A year of the shown account at once: choosing a shorter time then needs no request. */
  function loadHistory() {
    var account = current();
    var asOf = account && account.numbers && account.numbers.as_of;
    if (!asOf || loadingHistory[account.id] || (histories[account.id] && histories[account.id].asOf === asOf)) return;
    loadingHistory[account.id] = true;
    api.get("/me/social-accounts/" + account.id + "/history?days=365").then(function (answer) {
      return { asOf: asOf, points: answer.points };
    }, function (error) {
      if (error.code === "not_authenticated") api.go("/login/");
      return histories[account.id] || { asOf: null, points: null }; // tried again at the next look
    }).then(function (answer) {
      delete loadingHistory[account.id];
      histories[account.id] = answer;
      draw();
      if (answer.asOf === asOf) loadHistory(); // newer numbers, or another account, may have come meanwhile
    });
  }

  function updateNow(account, container) {
    run(container, api.post("/me/social-accounts/" + account.id + "/sync").then(loadKit));
  }

  /* ---- Connected accounts ---------------------------------------------------------------------------------------- */

  function showAccounts() {
    var list = el("accounts");
    var all = accounts || me.accounts;
    list.textContent = "";
    Object.keys(PLATFORMS).forEach(function (platform) {
      var mine = all.filter(function (account) { return account.platform === platform; });
      mine.forEach(function (account) {
        var working = account.status === "active";
        var row = addRow(list, platform, kit.name(account),
          PLATFORMS[platform] + (working ? ": connected" : ": needs connecting again"));
        if (!working) addConnect(row, platform, "Reconnect");
        if (account.id && all.length > 1) addDisconnect(row, account);
      });
      if (!mine.length) addConnect(addRow(list, platform, PLATFORMS[platform], "Not connected"), platform, "Connect");
    });
  }

  function addRow(list, platform, name, note) {
    var row = document.createElement("li");
    var left = document.createElement("div");
    var icon = document.createElement("span");
    var text = document.createElement("div");
    var title = document.createElement("span");
    var small = document.createElement("span");
    row.className = "pc-acc-row";
    left.className = "pc-acc-left";
    icon.className = "pc-acc-icon";
    title.className = "pc-acc-name";
    small.className = "pc-acc-sub";
    icon.append(kit.icon(platform));
    title.textContent = name;
    small.textContent = note;
    text.append(title, small);
    left.append(icon, text);
    row.append(left);
    list.append(row);
    return row;
  }

  function addConnect(row, platform, label) {
    var link = document.createElement("a");
    link.className = "pc-tool-btn";
    link.href = api.startUrl(platform, { mode: "connect" });
    link.textContent = label;
    link.setAttribute("aria-label", label + " " + PLATFORMS[platform]);
    row.append(link);
  }

  function addDisconnect(row, account) {
    var button = document.createElement("button");
    button.type = "button";
    button.className = "pc-tool-btn";
    button.textContent = "Disconnect";
    button.setAttribute("aria-label", "Disconnect " + PLATFORMS[account.platform] + " " + kit.name(account));
    button.addEventListener("click", function () {
      opener = button;
      askDisconnect(account);
    });
    row.append(button);
  }

  function askDisconnect(account) {
    leaving = account;
    showStatus("");
    el("disconnect-text").textContent =
      "Disconnect " + kit.name(account) + " from peach club.? We stop reading it at once and erase its numbers within 7 " +
      "days. Connecting it again before then brings them back." +
      (account.platform === "youtube"
        ? " Other channels of the same Google account also have to be connected again." : "");
    el("disconnect-code").value = "";
    el("disconnect-code-field").hidden = !me.two_factor.enabled;
    el("disconnect").hidden = false;
    (me.two_factor.enabled ? el("disconnect-code") : el("disconnect-submit")).focus();
  }

  function closeDisconnect() {
    leaving = null;
    el("disconnect").hidden = true;
    el("disconnect-code").value = "";
  }

  el("disconnect-cancel").addEventListener("click", function () {
    closeDisconnect();
    showStatus("");
    opener.focus();
  });

  el("disconnect").addEventListener("submit", function (event) {
    event.preventDefault();
    var account = leaving;
    var code = el("disconnect-code").value.trim();
    if (me.two_factor.enabled && !code) return el("disconnect-code").focus();
    run(el("disconnect"), api.post("/me/social-accounts/" + account.id + "/disconnect", { code: code || null })
      .then(function (answer) {
        closeDisconnect();
        accounts = (accounts || me.accounts).filter(function (other) { return other.id !== account.id; });
        delete details[account.id];
        delete histories[account.id];
        if (!current()) show(accounts.length ? accounts[0].id : null);
        draw();
        showAccounts();
        showStatus(kit.name(account) + " is disconnected.", "success");
        addSettingsLinks(answer.access_left);
        return loadKit();
      }));
  });

  /** Our copy is gone, but the platform may still list us. */
  function addSettingsLinks(platforms) {
    platforms.forEach(function (platform) {
      var link = document.createElement("a");
      link.href = SETTINGS[platform];
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Remove peach club. there too";
      el("status").append(" " + PLATFORMS[platform] + " may still list us as connected. ", link, ".");
    });
  }

  /* ---- Lanes ---------------------------------------------------------------------------------------------------------- */

  function laneBoxes() { return Array.from(el("lanes-chips").querySelectorAll("input")); }

  function showLanes() {
    el("lanes-display").textContent = "";
    me.lanes.forEach(function (lane) { el("lanes-display").append(kit.lane(lane)); });
  }

  function editLanes(open) {
    el("edit-lanes-btn").setAttribute("aria-expanded", String(open));
    el("edit-lanes-btn").hidden = open;
    el("lanes-drawer").classList.toggle("is-open", open);
    el("lanes-drawer").inert = !open;
    laneBoxes().forEach(function (box) { box.checked = me.lanes.indexOf(box.value) !== -1; });
    countLanes();
    (open ? laneBoxes()[0] : el("edit-lanes-btn")).focus();
  }

  function countLanes() {
    var picked = laneBoxes().filter(function (box) { return box.checked; }).length;
    el("lanes-count").textContent = picked + " of 3";
    laneBoxes().forEach(function (box) { box.disabled = !box.checked && picked >= 3; });
  }

  el("lanes-chips").addEventListener("change", countLanes);
  el("edit-lanes-btn").addEventListener("click", function () { showStatus(""); editLanes(true); });
  el("cancel-lanes-btn").addEventListener("click", function () { showStatus(""); editLanes(false); });
  el("lanes-form").addEventListener("submit", function (event) {
    event.preventDefault();
    var picked = laneBoxes().filter(function (box) { return box.checked; }).map(function (box) { return box.value; });
    if (!picked.length) return showStatus("Pick at least one lane.", "error", el("lanes-form"));
    run(el("lanes-form"), api.patch("/me", { lanes: picked }).then(function (answer) {
      me.lanes = answer.lanes;
      showLanes();
      editLanes(false);
      draw();
      showStatus("Your lanes are saved.", "success");
    }));
  });

  /* ---- Profile -------------------------------------------------------------------------------------------------------- */

  /** One form: at the top of the dashboard right after sign-up, under Account from then on. */
  function placeProfile() {
    var place = el(welcome && view === "dashboard" ? "profile-start" : "profile-home");
    if (el("profile-card").parentNode !== place) place.append(el("profile-card"));
    el("profile-title").textContent = welcome ? "Complete your profile" : "Your profile";
    el("profile-skip").hidden = !welcome;
  }

  profileForm.onSave(function (profile) {
    run(el("profile"), api.patch("/me/profile", profile).then(function (answer) {
      var first = welcome;
      me.profile = answer;
      welcome = false;
      profileForm.fill(answer);
      placeProfile();
      draw();
      showStatus("Your profile is saved." + (first ? " You can change it under Account." : ""), "success", first ? null : el("profile"));
    }, function (error) {
      error.text = profileForm.explain(error, api.message(error.code));
      throw error;
    }));
  });

  el("profile-skip").addEventListener("click", function () {
    welcome = false;
    profileForm.fill(me.profile); // what was typed isn't kept: skipping sends nothing
    placeProfile();
    showStatus("No problem. You find your profile under Account whenever you like.", "");
  });

  /* ---- Deleting the account ---------------------------------------------------------------------------------------- */

  function showDelete(open) {
    el("delete-intro").hidden = open;
    el("delete").hidden = !open;
    ["delete-handle", "delete-code"].forEach(function (id) { el(id).value = ""; });
    showStatus("");
  }

  el("delete-open").addEventListener("click", function () {
    showDelete(true);
    el("delete-expected").textContent = me.handle;
    el("delete-code-field").hidden = !me.two_factor.enabled;
    el("delete-handle").focus();
  });
  el("delete-cancel").addEventListener("click", function () {
    showDelete(false);
    el("delete-open").focus();
  });

  el("delete").addEventListener("submit", function (event) {
    event.preventDefault();
    var handle = el("delete-handle").value.trim();
    var code = el("delete-code").value.trim();
    if (!handle) return el("delete-handle").focus();
    if (me.two_factor.enabled && !code) return el("delete-code").focus();
    if (handle.replace(/^@/, "").toLowerCase() !== me.handle.toLowerCase()) {
      return showStatus("That isn't your handle. It is " + me.handle + ".", "error", el("delete"));
    }
    run(el("delete"), api.post("/me/delete", { handle: handle, code: code || null }).then(function (answer) {
      stopLooking();
      forgetSecrets();
      showStatus("Your account is deleted, and we erase everything in it within 7 days.", "success");
      addSettingsLinks(answer.access_left);
      el("content").remove();
      ["log-out", "switch", "dock"].forEach(function (id) { el(id).hidden = true; });
    }));
  });

  /* ---- Leaving the page ---------------------------------------------------------------------------------------------- */

  el("retry").addEventListener("click", function () { showStatus(""); load(); });

  el("log-out").addEventListener("click", function () {
    run(el("log-out").parentNode, api.post("/auth/logout").then(api.leave));
  });

  // Back button after logging out: browsers may show a copy of the page as it was left. So leave it empty.
  window.addEventListener("pagehide", function () {
    stopLooking();
    if (!el("content")) return; // the account was just deleted
    forgetSecrets();
    el("content").hidden = true;
    el("nav-handle").textContent = "";
  });
  window.addEventListener("pageshow", function (event) {
    if (event.persisted) window.location.reload();
  });

  /* ---- Two-factor authentication ------------------------------------------------------------------------------ */

  function showPanel(name) {
    PANELS.forEach(function (panel) { el("two-factor-" + panel).hidden = panel !== name; });
    var left = me.two_factor.recovery_codes_left;
    el("codes-left").textContent = left === 1 ? "1 recovery code left" : left + " recovery codes left";
    draw(); // it counts towards the kit's readiness
  }

  function showCodes(codes) {
    var text = codes.join("\n") + "\n";
    forgetSecrets(); // the setup key, or the codes these replace
    codes.forEach(function (code) {
      var item = document.createElement("li");
      item.textContent = code;
      el("codes").append(item);
    });
    el("copy-codes").onclick = function () { copy(el("copy-codes"), text); };
    el("download-codes").href = URL.createObjectURL(new Blob(["peach club. recovery codes\n\n" + text]));
    me.two_factor = { enabled: true, recovery_codes_left: codes.length };
    showPanel("codes");
    el("copy-codes").focus();
  }

  el("turn-on").addEventListener("click", function () {
    run(el("two-factor-off"), api.post("/me/two-factor/setup").then(function (setup) {
      el("setup-key").textContent = setup.secret.match(/.{1,4}/g).join(" ");
      el("copy-key").onclick = function () { copy(el("copy-key"), setup.secret); };
      el("open-app").href = setup.uri;
      showPanel("setup");
      el("copy-key").focus();
    }));
  });

  el("two-factor-setup").addEventListener("submit", function (event) {
    event.preventDefault();
    var code = el("setup-code").value.trim();
    if (!code) return el("setup-code").focus();
    run(el("two-factor-setup"), api.post("/me/two-factor/confirm", { code: code }).then(function (answer) {
      showCodes(answer.recovery_codes);
      showStatus("Two-factor authentication is on. Your other devices were logged out.", "success");
    }));
  });

  document.querySelectorAll("[data-ask]").forEach(function (button) {
    button.addEventListener("click", function () {
      asking = button.getAttribute("data-ask");
      var off = asking === "disable";
      el("ask-label").textContent =
        "Type a code from your app, or a recovery code, to " + (off ? "turn this off." : "replace all your recovery codes.");
      el("ask-submit").textContent = off ? "Turn off" : "Get new codes";
      el("ask-code").value = "";
      showStatus("");
      showPanel("ask");
      el("ask-code").focus();
    });
  });

  el("two-factor-ask").addEventListener("submit", function (event) {
    event.preventDefault();
    var code = el("ask-code").value.trim();
    if (!code) return el("ask-code").focus();
    run(el("two-factor-ask"), api.post("/me/two-factor/" + asking, { code: code }).then(function (answer) {
      if (answer) return showCodes(answer.recovery_codes);
      forgetSecrets();
      me.two_factor = { enabled: false, recovery_codes_left: 0 };
      showPanel("off");
      showStatus("Two-factor authentication is off.", "success");
    }));
  });

  document.querySelectorAll("[data-close]").forEach(function (button) {
    button.addEventListener("click", function () {
      forgetSecrets();
      showStatus("");
      var panel = me.two_factor.enabled ? "on" : "off";
      showPanel(panel);
      el("two-factor-" + panel).querySelector("button").focus();
    });
  });

  /* ---- Start: notes from the sign-in, in the address -------------------------------------------------------------- */

  try { window.sessionStorage.removeItem("pc-signup-draft"); } catch (error) { /* the login page's form: done with it */ }

  var query = new URLSearchParams(window.location.search);
  if (query.get("error")) showError({ code: query.get("error") });
  else if (query.get("new")) {
    welcome = true;
    showStatus("Your handle is yours. Welcome to peach club.", "success");
  } else if (query.get("notice") === "already_member") {
    showStatus("You already have an account, so we logged you in.", "success");
  } else if (Object.prototype.hasOwnProperty.call(PLATFORMS, query.get("connected"))) {
    showStatus(PLATFORMS[query.get("connected")] + " is connected.", "success");
  }
  if (window.location.search) window.history.replaceState(null, "", window.location.pathname);
  load();
})();
