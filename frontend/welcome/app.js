/* The logged-in creator's page: media kit, connected accounts, two-factor authentication, leaving. */
(function () {
  "use strict";

  var api = window.PeachApi;
  var kit = window.PeachKit;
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
  var audiences = {}; // by account id: {asOf, rows}
  var slow = false; // stopped waiting for numbers that are on their way
  var leaving = null; // the account being disconnected
  var timer = 0;
  var round = 0; // of looking at the numbers: answers from an earlier round are out of date
  var loading = {}; // audiences on their way, by account id

  function el(id) { return document.getElementById(id); }

  /** At the top of the page, or at the end of the form it belongs to. */
  function showStatus(text, tone, form) {
    if (form) form.append(el("status"));
    else document.querySelector(".pc-welcome").prepend(el("status"));
    el("status").textContent = text;
    el("status").className = "pc-status" + (tone ? " is-" + tone : "");
    el("status").hidden = !text;
    if (text) el("status").scrollIntoView({ block: "nearest" });
  }

  function showError(error, form) {
    if (error.code === "not_authenticated") return api.go("/login/");
    showStatus(api.message(error.code), "error", form);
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
    var buttons = container.querySelectorAll("button");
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
        el("loading").hidden = true;
        el("content").hidden = false;
        el("log-out").hidden = false;
        el("title").textContent = "Hi, @" + me.handle;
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

  /* ---- Media kit ------------------------------------------------------------------------------------------------ */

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
      drawKit();
      showAccounts();
      accounts.forEach(loadAudience);
    }, function (error) {
      if (mine !== round) return;
      if (error.code === "not_authenticated") return api.go("/login/");
      if (accounts) return; // what is on the screen is still right
      var again = document.createElement("button");
      again.type = "button";
      again.className = "pc-plain-btn";
      again.textContent = "Try again";
      again.addEventListener("click", loadKit);
      var text = document.createElement("p");
      text.textContent = "We can't show your numbers right now. " + api.message(error.code);
      el("kit").replaceChildren(text, again);
    });
  }

  function drawKit() {
    if (!el("kit")) return; // the account was just deleted
    var rows = {};
    Object.keys(audiences).forEach(function (id) { rows[id] = audiences[id].rows; });
    kit.draw(el("kit"), me, accounts, rows, { slow: slow, onUpdate: updateNow });
  }

  function loadAudience(account) {
    var known = audiences[account.id];
    if (!account.numbers || loading[account.id] || (known && known.asOf === account.numbers.as_of)) return;
    loading[account.id] = true;
    api.get("/me/social-accounts/" + account.id + "/stats").then(function (stats) {
      audiences[account.id] = { asOf: account.numbers.as_of, rows: stats.audience };
    }, function () {
      audiences[account.id] = known || { asOf: null, rows: null }; // tried again at the next look
    }).then(function () {
      delete loading[account.id];
      drawKit();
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
        var row = addRow(list, kit.name(account), PLATFORMS[platform] + (working ? "" : ": needs connecting again"));
        if (!working) addConnect(row, platform, "Reconnect");
        if (account.id && all.length > 1) addDisconnect(row, account);
      });
      if (!mine.length) addConnect(addRow(list, PLATFORMS[platform], "Not connected"), platform, "Connect");
    });
  }

  function addRow(list, name, note) {
    var row = document.createElement("li");
    var text = document.createElement("span");
    var small = document.createElement("small");
    small.textContent = note;
    text.append(name, small);
    row.append(text);
    list.append(row);
    return row;
  }

  function addConnect(row, platform, label) {
    var link = document.createElement("a");
    link.className = "pc-plain-btn";
    link.href = api.startUrl(platform, { mode: "connect" });
    link.textContent = label;
    link.setAttribute("aria-label", label + " " + PLATFORMS[platform]);
    row.append(link);
  }

  function addDisconnect(row, account) {
    var button = document.createElement("button");
    button.type = "button";
    button.className = "pc-plain-btn";
    button.textContent = "Disconnect";
    button.setAttribute("aria-label", "Disconnect " + PLATFORMS[account.platform] + " " + kit.name(account));
    button.addEventListener("click", function () { askDisconnect(account); });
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

  el("disconnect-cancel").addEventListener("click", function () { closeDisconnect(); showStatus(""); });

  el("disconnect").addEventListener("submit", function (event) {
    event.preventDefault();
    var account = leaving;
    var code = el("disconnect-code").value.trim();
    if (me.two_factor.enabled && !code) return el("disconnect-code").focus();
    run(el("disconnect"), api.post("/me/social-accounts/" + account.id + "/disconnect", { code: code || null })
      .then(function (answer) {
        closeDisconnect();
        accounts = accounts.filter(function (other) { return other.id !== account.id; });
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
  el("delete-cancel").addEventListener("click", function () { showDelete(false); });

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
      el("log-out").hidden = true;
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
  });
  window.addEventListener("pageshow", function (event) {
    if (event.persisted) window.location.reload();
  });

  /* ---- Two-factor authentication ------------------------------------------------------------------------------ */

  function showPanel(name) {
    PANELS.forEach(function (panel) { el("two-factor-" + panel).hidden = panel !== name; });
    var left = me.two_factor.recovery_codes_left;
    el("codes-left").textContent = left === 1 ? "1 recovery code left" : left + " recovery codes left";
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
  }

  el("turn-on").addEventListener("click", function () {
    run(el("two-factor-off"), api.post("/me/two-factor/setup").then(function (setup) {
      el("setup-key").textContent = setup.secret.match(/.{1,4}/g).join(" ");
      el("copy-key").onclick = function () { copy(el("copy-key"), setup.secret); };
      el("open-app").href = setup.uri;
      showPanel("setup");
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
      showPanel(me.two_factor.enabled ? "on" : "off");
    });
  });

  /* ---- Start: notes from the sign-in, in the address -------------------------------------------------------------- */

  try { window.sessionStorage.removeItem("pc-signup-draft"); } catch (error) { /* the login page's form: done with it */ }

  var query = new URLSearchParams(window.location.search);
  if (query.get("error")) showError({ code: query.get("error") });
  else if (query.get("new")) showStatus("Your handle is yours. Welcome to peach club.", "success");
  else if (query.get("notice") === "already_member") {
    showStatus("You already have an account, so we logged you in.", "success");
  } else if (Object.prototype.hasOwnProperty.call(PLATFORMS, query.get("connected"))) {
    showStatus(PLATFORMS[query.get("connected")] + " is connected.", "success");
  }
  if (window.location.search) window.history.replaceState(null, "", window.location.pathname);
  load();
})();
