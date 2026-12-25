(function () {
  "use strict";

  // Everything here is checked again by the server; this only gives quicker answers.
  var MAX_NICHES = 3;
  var HANDLE_RE = /^[a-z0-9](?:[a-z0-9-]{1,28}[a-z0-9])$/;
  var api = window.PeachApi;
  var DRAFT_KEY = "pc-signup-draft"; // the form survives the trip to Google or Meta, for when it has to be fixed

  var DEAL_TOASTS = [
    {
      now: "now",
      title: "Hey, you got a new brand deal",
      sub: "Tap to see who it’s from."
    },
    {
      now: "2m ago",
      title: "Minimalist · 1 Reel + 2 Stories",
      sub: "Skincare launch brief · ₹45,000"
    },
    {
      now: "14m ago",
      title: "Nothing India · Creator Drop",
      sub: "Unboxing & POV reel · Paid collab"
    }
  ];

  var modeInputs = document.querySelectorAll('input[name="auth-mode"]');
  var eyebrowText = document.getElementById("auth-eyebrow-text");
  var authTitle = document.getElementById("auth-title");
  var authLede = document.getElementById("auth-lede");
  var authStatus = document.getElementById("auth-status");
  var signupFields = document.getElementById("signup-fields");

  var handleInput = document.getElementById("creator-handle");
  var handleWrap = document.getElementById("handle-wrap");
  var handlePill = document.getElementById("handle-pill");

  var nicheInputs = document.querySelectorAll('input[name="niche"]');
  var nicheCount = document.getElementById("niche-count");

  var acceptTerms = document.getElementById("accept-terms");
  var stepAccount = document.getElementById("step-account");
  var stepCode = document.getElementById("step-code");
  var accountChoices = document.getElementById("account-choices");
  var codeInput = document.getElementById("login-code");
  var codeKind = document.getElementById("code-kind");
  var recoveryCode = false;

  var oauthButtons = document.querySelectorAll("[data-provider]");
  var igLabel = document.querySelector('[data-oauth-label="instagram"]');
  var ytLabel = document.querySelector('[data-oauth-label="youtube"]');

  var switchPrompt = document.getElementById("switch-prompt");
  var switchModeBtn = document.getElementById("switch-mode-btn");

  var dealToast = document.getElementById("deal-toast");
  var dealNow = document.getElementById("deal-now");
  var dealTitle = document.getElementById("deal-title");
  var dealSub = document.getElementById("deal-sub");

  var previewKicker = document.getElementById("preview-kicker");
  var previewBadgeText = document.getElementById("preview-badge-text");
  var previewAvatar = document.getElementById("preview-avatar");
  var previewMonogram = document.getElementById("preview-monogram");
  var previewName = document.getElementById("preview-name");
  var previewHandle = document.getElementById("preview-handle");
  var previewTags = document.getElementById("preview-tags");
  var previewIgVal = document.getElementById("preview-ig-val");
  var previewIgSub = document.getElementById("preview-ig-sub");
  var previewYtVal = document.getElementById("preview-yt-val");
  var previewYtSub = document.getElementById("preview-yt-sub");

  var currentMode = "login";
  var dealIdx = 0;
  var providers = null; // null = not known, or the server can't be reached
  var handleAnswers = {}; // handle -> null (free) | "taken" | "reserved" | "invalid"
  var handleCheckTimer = null;

  function loadProviders() {
    return api.get("/auth/providers", 8000).then(
      function (data) { providers = data; },
      function () { providers = null; }
    );
  }

  function sanitizeHandle(raw) {
    return raw
      .toLowerCase()
      .replace(/^@+/, "")
      .replace(/[\s_]+/g, "-")
      .replace(/[^a-z0-9-]/g, "")
      .replace(/-{2,}/g, "-")
      .replace(/^-+/, "");
  }

  function getHandleState(slug) {
    var clean = slug.replace(/-+$/, "");
    if (!clean) {
      return { valid: false, reason: "Pick a handle for your link.", pill: "peachclub.live/@you", cls: "" };
    }
    if (!HANDLE_RE.test(clean)) {
      return { valid: false, reason: api.message("invalid_handle"), pill: "3 characters or more", cls: "is-taken" };
    }
    var answer = Object.prototype.hasOwnProperty.call(handleAnswers, clean) ? handleAnswers[clean] : undefined;
    if (answer) {
      return {
        valid: false,
        reason: api.message({ taken: "handle_taken", reserved: "handle_reserved" }[answer] || "invalid_handle"),
        pill: answer === "taken" ? "Taken" : "Not available",
        cls: "is-taken"
      };
    }
    // Never "Available" before the server said so.
    return { valid: true, clean: clean, pill: answer === null ? "Available" : "", cls: answer === null ? "is-valid" : "" };
  }

  function checkHandle(clean) {
    clearTimeout(handleCheckTimer);
    if (Object.prototype.hasOwnProperty.call(handleAnswers, clean)) return;
    handlePill.textContent = "Checking...";
    handleCheckTimer = setTimeout(function () {
      api.get("/creators/handles/" + encodeURIComponent(clean) + "/availability", 5000).then(
        function (data) {
          handleAnswers[clean] = data.available ? null : data.reason;
        },
        function () {} // no answer: say nothing about it. The server checks again when signing up.
      ).then(function () {
        if (handleInput.value.replace(/-+$/, "") === clean) updateHandleUI(true);
      });
    }, 300);
  }

  function getSelectedNiches() {
    var picked = [];
    nicheInputs.forEach(function (input) {
      if (input.checked) picked.push(input.value);
    });
    return picked;
  }

  function showStatus(msg, tone) {
    authStatus.textContent = msg;
    authStatus.className = "pc-status" + (tone ? " is-" + tone : "");
    authStatus.hidden = false;
    authStatus.scrollIntoView({ block: "nearest" }); // on a phone the buttons are far below it
  }

  function clearStatus() {
    authStatus.hidden = true;
    authStatus.textContent = "";
    authStatus.className = "pc-status";
  }

  function updateHandleUI(skipRemoteCheck) {
    var clean = sanitizeHandle(handleInput.value);
    if (handleInput.value !== clean) {
      handleInput.value = clean;
    }

    var state = getHandleState(clean);
    handlePill.textContent = state.pill;
    handlePill.className = "pc-handle-pill" + (state.cls ? " " + state.cls : "");
    handleWrap.classList.toggle("is-invalid", Boolean(clean) && !state.valid);

    clearTimeout(handleCheckTimer);
    if (!skipRemoteCheck && state.valid) {
      checkHandle(state.clean);
    }

    if (currentMode === "signup") {
      syncPreviewCard();
    }
    return state;
  }

  function renderPreviewTags(tags) {
    previewTags.innerHTML = "";
    tags.forEach(function (label) {
      var span = document.createElement("span");
      span.className = "pc-kit-tag";
      span.textContent = label;
      previewTags.appendChild(span);
    });
  }

  function syncPreviewCard() {
    if (currentMode === "login") {
      previewKicker.textContent = "Verified Media Kit";
      previewBadgeText.textContent = "API Verified";
      previewAvatar.hidden = false;
      previewMonogram.hidden = true;
      previewName.textContent = "Ananya Verma";
      previewHandle.textContent = "peachclub.live/@ananya-glowlab · Mumbai";
      renderPreviewTags(["Skincare", "Lifestyle"]);
      previewIgVal.textContent = "148.2K";
      previewIgSub.textContent = "4.8% ER · 64.2K views";
      previewYtVal.textContent = "84.5K";
      previewYtSub.textContent = "5.3% ER · 32.1K views";
      return;
    }

    var slug = handleInput.value.replace(/-+$/, "");
    var niches = getSelectedNiches();

    previewKicker.textContent = "Your Link Preview";
    previewBadgeText.textContent = slug.length >= 3 ? "Ready to Sync" : "Draft Kit";
    previewAvatar.hidden = true;
    previewMonogram.hidden = false;
    previewMonogram.textContent = slug ? slug.charAt(0).toUpperCase() : "P";
    previewName.textContent = slug ? "@" + slug : "Your Creator Kit";
    previewHandle.textContent = "peachclub.live/@" + (slug || "your-handle") + " · India";
    renderPreviewTags(niches.length ? niches : ["Pick up to 3 lanes"]);
    previewIgVal.textContent = "148.2K";
    previewIgSub.textContent = "4.8% ER · 64.2K views";
    previewYtVal.textContent = "84.5K";
    previewYtSub.textContent = "5.3% ER · 32.1K views";
  }

  function setMode(nextMode, skipHash) {
    currentMode = nextMode === "signup" ? "signup" : "login";
    var isSignup = currentMode === "signup";

    modeInputs.forEach(function (radio) {
      radio.checked = radio.value === currentMode;
    });

    signupFields.hidden = !isSignup;
    clearStatus();
    handleWrap.classList.remove("is-invalid");

    if (isSignup) {
      eyebrowText.textContent = "Join the scene";
      authTitle.innerHTML = "Claim your <span>spot.</span>";
      authLede.textContent = "Reserve your peachclub.live link, pick your lanes, and connect Instagram or YouTube to verify your audience.";
      igLabel.textContent = "Sign up with Instagram";
      ytLabel.textContent = "Sign up with YouTube";
      switchPrompt.textContent = "Already in the club?";
      switchModeBtn.textContent = "Log in instead";
    } else {
      eyebrowText.textContent = "Creator Portal";
      authTitle.innerHTML = "Back in the <span>club.</span>";
      authLede.textContent = "Connect Instagram or YouTube to open your verified media kit, sync live insights, and catch incoming brand deals.";
      igLabel.textContent = "Continue with Instagram";
      ytLabel.textContent = "Continue with YouTube";
      switchPrompt.textContent = "New to peach club.?";
      switchModeBtn.textContent = "Claim your handle";
    }

    if (!skipHash && window.history && window.history.replaceState) {
      window.history.replaceState(null, "", window.location.pathname + "#" + currentMode); // also drops ?step=
    }

    syncPreviewCard();
  }

  modeInputs.forEach(function (radio) {
    radio.addEventListener("change", function () {
      if (radio.checked) setMode(radio.value);
    });
  });

  switchModeBtn.addEventListener("click", function () {
    setMode(currentMode === "login" ? "signup" : "login");
    if (currentMode === "signup" && handleInput) {
      handleInput.focus();
    }
  });

  handleInput.addEventListener("input", function () {
    clearStatus();
    updateHandleUI();
  });

  nicheInputs.forEach(function (input) {
    input.addEventListener("change", function () {
      var selected = getSelectedNiches();
      if (selected.length > MAX_NICHES) {
        input.checked = false;
        showStatus("Pick up to " + MAX_NICHES + " creator lanes for your media kit.", "error");
        return;
      }
      clearStatus();
      nicheCount.textContent = selected.length + " / " + MAX_NICHES + " selected";
      if (currentMode === "signup") {
        syncPreviewCard();
      }
    });
  });

  function signupForm() {
    var state = updateHandleUI(true);
    var niches = getSelectedNiches();
    if (!state.valid) {
      handleWrap.classList.add("is-invalid");
      handleInput.focus();
      showStatus(state.reason, "error");
      return null;
    }
    if (!niches.length) {
      showStatus(api.message("invalid_lanes"), "error");
      return null;
    }
    if (!acceptTerms.checked) {
      acceptTerms.focus();
      showStatus(api.message("terms_required"), "error");
      return null;
    }
    return { mode: "signup", handle: state.clean, lanes: niches.join(",").toLowerCase(), accept_terms: "1" };
  }

  function setBusy(busy) {
    oauthButtons.forEach(function (btn) { btn.disabled = busy; });
  }

  function startSignIn(platform) {
    var params = currentMode === "signup" ? signupForm() : { mode: "login" };
    if (!params) return;
    if (currentMode === "signup") saveDraft();
    else forgetDraft();
    setBusy(true);
    // Not known yet, or not reachable a moment ago: ask (again) before sending anyone away.
    (providers ? Promise.resolve() : loadProviders()).then(function () {
      if (providers && providers[platform].enabled && (currentMode === "login" || providers.signups_enabled)) {
        window.location.assign(api.startUrl(platform, params));
        return;
      }
      setBusy(false);
      if (providers) {
        showStatus(api.message(providers[platform].enabled ? "signups_paused" : "platform_unavailable"), "error");
        providers = null; // ask again next time
      } else {
        // Until the API is live, this is what everyone on peachclub.live sees. Then change it to message("offline").
        showStatus("Creator sign-in opens soon. We're finishing the last checks.", "info");
      }
    });
  }

  oauthButtons.forEach(function (btn) {
    btn.addEventListener("click", function () { startSignIn(btn.getAttribute("data-provider")); });
  });
  window.addEventListener("pageshow", function (event) { // back button
    setBusy(false);
    var secondStep = document.getElementById("sign-in-options").hidden;
    if (event.persisted && secondStep) window.location.reload(); // it may be over by now
  });

  function saveDraft() {
    try {
      window.sessionStorage.setItem(
        DRAFT_KEY,
        JSON.stringify({ handle: handleInput.value, lanes: getSelectedNiches(), terms: acceptTerms.checked })
      );
    } catch (error) { /* private mode: they type it again */ }
  }

  function forgetDraft() {
    try { window.sessionStorage.removeItem(DRAFT_KEY); } catch (error) { /* there is none */ }
  }

  /** The form of the last attempt in this tab, or null if that wasn't a sign-up. */
  function readDraft() {
    try { return JSON.parse(window.sessionStorage.getItem(DRAFT_KEY)); } catch (error) { return null; }
  }

  function restoreDraft() {
    try {
      var draft = readDraft();
      if (!draft) return;
      handleInput.value = draft.handle;
      acceptTerms.checked = draft.terms;
      nicheInputs.forEach(function (input) { input.checked = draft.lanes.indexOf(input.value) >= 0; });
      nicheCount.textContent = draft.lanes.length + " / " + MAX_NICHES + " selected";
      updateHandleUI();
    } catch (error) { /* nothing usable */ }
  }

  /* ---- Second step: which account, or a 2FA code ------------------------------------------------------------ */

  function showStep(name) {
    document.querySelector(".pc-seg").hidden = Boolean(name);
    document.getElementById("sign-in-options").hidden = Boolean(name);
    stepAccount.hidden = name !== "account";
    stepCode.hidden = name !== "code";
  }

  var connecting = false; // a logged-in creator adding an account: back to the welcome page, not the login form

  /** Resolves when the step is on screen, or the reason why not. */
  function openPendingStep() {
    if (stepAccount.hidden && stepCode.hidden) { // just arrived: no sign-in buttons that would start a second one
      showStep("loading");
      eyebrowText.textContent = "One more step";
      authTitle.textContent = "Almost there";
      authLede.textContent = "One moment...";
    }
    return api.get("/auth/pending").then(function (pending) {
      connecting = pending.mode === "connect";
      showStep(pending.step);
      eyebrowText.textContent = "One more step";
      if (pending.step === "account") {
        authTitle.textContent = "Which account?";
        authLede.textContent = "You shared more than one Instagram account. Pick the one to use here.";
        accountChoices.textContent = "";
        pending.accounts.forEach(function (account) {
          var button = document.createElement("button");
          button.type = "button";
          button.className = "pc-choice";
          button.textContent = account.username ? "@" + account.username : "Account " + account.id;
          button.addEventListener("click", function () {
            finishStep("/auth/pending/account", { account_id: account.id }, stepAccount.querySelectorAll("button"));
          });
          accountChoices.appendChild(button);
        });
      } else {
        authTitle.textContent = "Enter your code";
        authLede.textContent = "Open your authenticator app and type the 6-digit code for peach club.";
        codeInput.focus();
      }
    }).catch(function (error) {
      if (error.code === "session_expired") return startOver(error.code);
      if (stepAccount.hidden && stepCode.hidden) {
        showStep(null);
        setMode("login", true); // ?step= stays, so that reloading tries again
      }
      showStatus(api.message(error.code), "error");
    });
  }

  function finishStep(path, body, buttons) {
    clearStatus();
    buttons.forEach(function (button) { button.disabled = true; });
    api.post(path, body).then(
      function (answer) {
        if (/^\/login\//.test(answer.next)) {
          codeInput.value = "";
          return openPendingStep(); // a code comes after choosing the account
        }
        api.go(answer.next);
        return new Promise(function () {}); // the buttons stay off while the next page loads
      },
      function (error) {
        if (error.code === "session_expired") return startOver(error.code);
        var minutes = Math.ceil(error.retryAfter / 60);
        showStatus(
          error.code === "rate_limited" && path === "/auth/pending/two-factor" && !recoveryCode
            ? "Too many tries. Use a recovery code, or wait " + minutes + (minutes === 1 ? " minute." : " minutes.")
            : api.message(error.code),
          "error"
        );
      }
    ).then(function () {
      buttons.forEach(function (button) { button.disabled = false; });
    });
  }

  function startOver(code) {
    var forgotten = api.remove("/auth/pending").catch(function () {}); // it ends by itself after 5 minutes anyway
    if (connecting) {
      forgotten.then(function () { api.go("/welcome/" + (code ? "?error=" + code : "")); });
      return;
    }
    showStep(null);
    setMode("login");
    if (code) showStatus(api.message(code), "error");
  }

  stepCode.addEventListener("submit", function (event) {
    event.preventDefault();
    var code = codeInput.value.trim();
    if (!code) return codeInput.focus();
    finishStep("/auth/pending/two-factor", { code: code }, stepCode.querySelectorAll("button"));
  });

  codeKind.addEventListener("click", function () {
    recoveryCode = !recoveryCode;
    clearStatus();
    codeInput.value = "";
    codeInput.inputMode = recoveryCode ? "text" : "numeric";
    codeInput.autocomplete = recoveryCode ? "off" : "one-time-code";
    document.getElementById("login-code-label").textContent = recoveryCode ? "Recovery code" : "6-digit code";
    codeKind.textContent = recoveryCode ? "Use the app's 6-digit code instead" : "Use a recovery code instead";
    codeInput.focus();
  });

  document.querySelectorAll("[data-start-over]").forEach(function (button) {
    button.addEventListener("click", function () { startOver(); });
  });

  dealToast.addEventListener("click", function () {
    dealIdx = (dealIdx + 1) % DEAL_TOASTS.length;
    var item = DEAL_TOASTS[dealIdx];
    dealNow.textContent = item.now;
    dealTitle.textContent = item.title;
    dealSub.textContent = item.sub;
    dealToast.classList.remove("is-pop");
    void dealToast.offsetWidth;
    dealToast.classList.add("is-pop");
  });

  // Start: #signup or #login, ?error=<code> after a failed sign-in, ?step=... when one more step is needed.
  var query = new URLSearchParams(window.location.search);
  var urlError = query.get("error");
  var signingUp = query.get("mode") === "signup" || window.location.hash.toLowerCase() === "#signup" ||
    Boolean(urlError && readDraft()); // after 10 minutes at Google or Meta, the server no longer knows
  setMode(signingUp ? "signup" : "login", true);
  if (urlError) {
    if (signingUp) restoreDraft();
    showStatus(api.message(urlError), "error");
    window.history.replaceState(null, "", window.location.pathname + "#" + currentMode); // not again on reload
  }
  if (query.has("step")) openPendingStep();
  loadProviders();
})();
