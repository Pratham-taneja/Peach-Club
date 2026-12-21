(function () {
  "use strict";

  var MAX_NICHES = 3;
  var HANDLE_RE = /^[a-z0-9](?:[a-z0-9-]{1,28}[a-z0-9])$/;
  var RESERVED_HANDLES = {
    admin: true,
    api: true,
    login: true,
    signup: true,
    support: true,
    peachclub: true,
    brands: true,
    creator: true
  };

  var ERROR_MESSAGES = {
    access_denied: "You canceled the OAuth sign-in request. Try again whenever you're ready.",
    missing_permissions: "Please grant all requested read-only insights permissions so we can verify your creator stats.",
    handle_taken: "That handle was just claimed — pick another handle to continue.",
    invalid_handle: "Handle must be 3–30 characters using lowercase letters, numbers, and hyphens.",
    invalid_lanes: "Pick between 1 and 3 creator lanes to continue.",
    no_account: "No Peachclub account is linked to that profile yet — switch to Sign up to claim your handle.",
    account_linked_elsewhere: "That social account is already linked to a different Peachclub profile.",
    no_youtube_channel: "No YouTube channel was found on that Google account.",
    session_expired: "Your sign-in session expired — please try connecting again.",
    state_mismatch: "Security check failed during OAuth redirect — please try again.",
    connect_failed: "Unable to complete social verification right now. Please try again.",
    ig_not_professional: "Instagram requires a Professional (Creator or Business) account — personal accounts aren't eligible.",
    below_ig_threshold: "Instagram creators need at least 1,000 followers to join Peachclub.",
    below_yt_threshold: "YouTube creators need at least 2,000 subscribers to join Peachclub.",
    yt_subscribers_hidden: "Please make your YouTube subscriber count public so we can verify the 2,000+ requirement."
  };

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
  var apiBase = getApiBase();
  var backendStatus = null; // null = backend unreachable, object = { ok, instagram, youtube }
  var handleAvailability = {}; // slug -> true | false
  var handleCheckTimer = null;
  var handleCheckSeq = 0;

  // The API address is fixed per site and never read from the page URL: a crafted ?api= link
  // could otherwise send creators to an attacker's OAuth flow from our page (docs/PLAN.md, G5).
  // On peachclub.live the API is on api.peachclub.live (docs/hosting-requirements.md, split
  // layout). Anywhere else (local dev) it is same-origin, with /api proxied to the backend.
  // The /api/connect paths belong to the legacy backend; M5 rewires them to /api/v1.
  function getApiBase() {
    // Inside the function: getApiBase() runs before code further down this file.
    var apiOrigins = {
      "peachclub.live": "https://api.peachclub.live",
      "www.peachclub.live": "https://api.peachclub.live"
    };
    var host = window.location.hostname;
    var origin = Object.prototype.hasOwnProperty.call(apiOrigins, host) ? apiOrigins[host] : "";
    return origin + "/api/connect";
  }

  function loadBackendStatus() {
    fetch(apiBase + "/status", { credentials: "include" })
      .then(function (res) {
        if (!res.ok) throw new Error("status_unavailable");
        return res.json();
      })
      .then(function (data) {
        if (data && data.ok) {
          backendStatus = {
            ok: true,
            instagram: Boolean(data.instagram),
            youtube: Boolean(data.youtube)
          };
        }
      })
      .catch(function () {
        backendStatus = null;
      });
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
      return { valid: false, reason: "Enter a handle to claim your link.", pill: "peachclub.live/@you", cls: "" };
    }
    if (clean.length < 3 || !HANDLE_RE.test(clean)) {
      return { valid: false, reason: "Handle must be 3–30 chars (letters, numbers, hyphens).", pill: "Min 3 chars", cls: "is-taken" };
    }
    if (RESERVED_HANDLES[clean]) {
      return { valid: false, reason: "@" + clean + " is reserved — try another handle.", pill: "Reserved", cls: "is-taken" };
    }
    if (handleAvailability[clean] === false) {
      return { valid: false, reason: "@" + clean + " is already claimed — try another handle.", pill: "Taken", cls: "is-taken" };
    }
    if (backendStatus && handleAvailability[clean] !== true) {
      return { valid: true, clean: clean, pill: "Checking...", cls: "" };
    }
    return { valid: true, clean: clean, pill: "Available", cls: "is-valid" };
  }

  function scheduleHandleAvailabilityCheck(clean) {
    if (handleCheckTimer) {
      clearTimeout(handleCheckTimer);
      handleCheckTimer = null;
    }
    if (!backendStatus || !HANDLE_RE.test(clean) || RESERVED_HANDLES[clean]) {
      return;
    }
    if (Object.prototype.hasOwnProperty.call(handleAvailability, clean)) {
      return;
    }

    var seq = ++handleCheckSeq;
    handleCheckTimer = setTimeout(function () {
      fetch(apiBase + "/handles/" + encodeURIComponent(clean) + "/available", {
        credentials: "include"
      })
        .then(function (res) {
          if (!res.ok) throw new Error("check_failed");
          return res.json();
        })
        .then(function (data) {
          if (seq !== handleCheckSeq) return;
          handleAvailability[clean] = Boolean(data && data.available);
          if (handleInput.value.replace(/-+$/, "") === clean) {
            updateHandleUI(true);
          }
        })
        .catch(function () {
          // Keep client-side validation if DB is not connected yet
        });
    }, 240);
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

    if (!skipRemoteCheck && state.valid) {
      scheduleHandleAvailabilityCheck(state.clean);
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
      window.history.replaceState(null, "", "#" + currentMode);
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

  oauthButtons.forEach(function (btn) {
    btn.addEventListener("click", function () {
      var provider = btn.getAttribute("data-provider");
      var providerName = provider === "instagram" ? "Instagram" : "YouTube";
      var niches = getSelectedNiches();
      var claimed = "";

      if (currentMode === "signup") {
        var state = updateHandleUI(true);
        if (!state.valid) {
          handleWrap.classList.add("is-invalid");
          handleInput.focus();
          showStatus(state.reason, "error");
          return;
        }
        if (!niches.length) {
          showStatus("Pick at least 1 creator lane (up to " + MAX_NICHES + ") to continue.", "error");
          return;
        }
        claimed = state.clean;
      }

      if (backendStatus && backendStatus[provider]) {
        var startParams = new URLSearchParams({ mode: currentMode });
        if (currentMode === "signup") {
          startParams.set("handle", claimed);
          startParams.set(
            "lanes",
            niches.map(function (l) { return l.toLowerCase(); }).join(",")
          );
        }
        window.location.assign(apiBase + "/" + provider + "/start?" + startParams.toString());
        return;
      }

      // Developer hints only on a local machine; creators on the live site get a plain message.
      var isLocal = /^(localhost|127\.0\.0\.1|\[::1\])$/.test(window.location.hostname);

      if (backendStatus && !backendStatus[provider]) {
        showStatus(
          isLocal
            ? providerName + " isn't configured in the backend's .env yet."
            : "Signing in with " + providerName + " is paused for a moment. Please try again later.",
          "error"
        );
        return;
      }

      showStatus(
        isLocal
          ? "The backend isn't reachable. Start it and proxy /api to it to try " + providerName + " sign-in."
          : "Creator sign-in opens soon. We're finishing the last checks with " + providerName + ".",
        isLocal ? "error" : "info"
      );
    });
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

  // Initialize from URL hash (#signup or #login) and ?error=<code>
  var initParams = new URLSearchParams(window.location.search);
  var urlError = initParams.get("error");
  var initialHash = window.location.hash.replace("#", "").toLowerCase();
  var signupErrorCodes = {
    handle_taken: true,
    invalid_handle: true,
    invalid_lanes: true,
    ig_not_professional: true,
    below_ig_threshold: true,
    below_yt_threshold: true,
    yt_subscribers_hidden: true
  };
  var initialMode = initialHash === "signup" || (urlError && signupErrorCodes[urlError]) ? "signup" : "login";
  setMode(initialMode, true);
  if (urlError) {
    showStatus(ERROR_MESSAGES[urlError] || "Authentication error (" + urlError + "). Please try again.", "error");
  }
  loadBackendStatus();
})();
