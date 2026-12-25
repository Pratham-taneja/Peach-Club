/* The logged-in creator's page: connected accounts, two-factor authentication, log out. */
(function () {
  "use strict";

  var api = window.PeachApi;
  var PLATFORMS = { instagram: "Instagram", youtube: "YouTube" };
  var PANELS = ["off", "setup", "codes", "on", "ask"];
  var me = null;
  var asking = ""; // "disable" or "recovery-codes"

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
    ["setup-code", "ask-code"].forEach(function (id) { el(id).value = ""; });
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

  function showAccounts() {
    var list = el("accounts");
    list.textContent = "";
    Object.keys(PLATFORMS).forEach(function (platform) {
      var mine = me.accounts.filter(function (account) { return account.platform === platform; });
      mine.forEach(function (account) {
        var working = account.status === "active";
        addRow(
          list,
          account.username ? "@" + account.username.replace(/^@/, "") : account.display_name || PLATFORMS[platform],
          PLATFORMS[platform] + (working ? "" : ": needs connecting again"),
          working ? null : platform,
          "Reconnect"
        );
      });
      if (!mine.length) addRow(list, PLATFORMS[platform], "Not connected", platform, "Connect");
    });
  }

  function addRow(list, name, note, connectPlatform, label) {
    var row = document.createElement("li");
    var text = document.createElement("span");
    var small = document.createElement("small");
    small.textContent = note;
    text.append(name, small);
    row.append(text);
    if (connectPlatform) {
      var link = document.createElement("a");
      link.className = "pc-plain-btn";
      link.href = api.startUrl(connectPlatform, { mode: "connect" });
      link.textContent = label;
      link.setAttribute("aria-label", label + " " + PLATFORMS[connectPlatform]);
      row.append(link);
    }
    list.append(row);
  }

  el("retry").addEventListener("click", function () { showStatus(""); load(); });

  el("log-out").addEventListener("click", function () {
    run(el("log-out").parentNode, api.post("/auth/logout").then(api.leave));
  });

  // Back button after logging out: browsers may show a copy of the page as it was left. So leave it empty.
  window.addEventListener("pagehide", function () {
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
