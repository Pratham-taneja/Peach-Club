/* Talking to the peach club. API: shared by the login and welcome pages. */
window.PeachApi = (function () {
  "use strict";

  // The address is fixed per site and never read from the page URL: a crafted link could otherwise send creators to
  // an attacker's sign-in (docs/PLAN.md, G5). Anywhere else (local development) it is this origin, with /api proxied.
  var API_ORIGINS = {
    "peachclub.live": "https://api.peachclub.live",
    "www.peachclub.live": "https://api.peachclub.live"
  };
  var host = window.location.hostname;
  var known = Object.prototype.hasOwnProperty.call(API_ORIGINS, host);
  var base = (known ? API_ORIGINS[host] : "") + "/api/v1";

  // Codes from backend/app/core/errors.py. Anything not listed gets the last one: codes are never shown as they are.
  var MESSAGES = {
    access_denied: "You cancelled the sign-in. Try again whenever you're ready.",
    account_deleted: "This account is being deleted. Write to peachclub.in@gmail.com in the next days if you want to keep it.",
    account_inactive: "This account isn't active. Write to peachclub.in@gmail.com if that's a surprise.",
    account_linked_elsewhere: "That account is already linked to another peach club. profile.",
    below_ig_threshold: "You need at least 1,000 Instagram followers to join.",
    below_yt_threshold: "You need at least 2,000 YouTube subscribers to join.",
    contact_details: "Please leave out links, @names, email addresses and phone numbers.",
    connect_failed: "We couldn't finish connecting. Please try again.",
    forbidden: "Please start again from this page.",
    handle_reserved: "That handle is reserved. Pick another one.",
    handle_taken: "That handle was just taken. Pick another one.",
    invalid_code: "That code isn't right, or it was already used. Wait for the next one and try again.",
    invalid_handle: "Handles are 3 to 30 letters, numbers or hyphens.",
    invalid_lanes: "Pick 1 to 3 lanes.",
    invalid_profile: "Please check your profile and try again.",
    last_account: "This is your only connected account, and how you log in. Connect another one first, or delete your account.",
    login_again: "For your security, please log in again first. Then try once more.",
    missing_permissions: "Please leave all the read-only permissions ticked, so we can read your stats.",
    needs_reconnect: "Please connect this account again first.",
    no_account: "No peach club. account uses that profile yet. Sign up to claim your handle.",
    no_instagram_account:
      "Instagram didn't share an account with us. It has to be a Professional one (Creator or Business), and you " +
      "have to tick it when Instagram asks.",
    no_youtube_channel: "That Google account has no YouTube channel. Try another one.",
    // Also when our own servers are the problem: the browser can't tell the two apart.
    offline: "We can't reach peach club. right now. Please try again in a minute, or check your connection.",
    not_found: "That isn't here any more. Please reload the page.",
    platform_unavailable: "That platform isn't answering, or is paused for a moment. Please try again later.",
    rate_limited: "Too many tries. Please wait a little.",
    service_unavailable: "We're having a short problem. Please try again in a minute.",
    session_expired: "That took too long. Please start again.",
    signups_paused: "Sign-ups are paused for a moment. Please try again later.",
    state_mismatch: "That sign-in didn't match this browser. Please start again.",
    terms_required: "Please confirm you're 18 or older and accept the Terms.",
    two_factor_off: "Two-factor authentication is already off.",
    two_factor_on: "Two-factor authentication is already on.",
    yt_subscribers_hidden: "Please make your subscriber count public on YouTube, then try again.",
    other: "Something went wrong. Please try again."
  };

  function message(code) {
    return Object.prototype.hasOwnProperty.call(MESSAGES, code) ? MESSAGES[code] : MESSAGES.other;
  }

  /** For an answer that isn't ours, such as the error page of a server in between. */
  function codeForStatus(status) {
    return status === 429 ? "rate_limited" : status >= 500 ? "service_unavailable" : "other";
  }

  /** Resolves with the JSON answer (null if empty). Rejects with {code, retryAfter, details}; never hangs. */
  function request(method, path, body, timeoutMs) {
    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); }, timeoutMs || 15000);
    var options = { method: method, credentials: "include", signal: controller.signal, headers: {} };
    if (method !== "GET") options.headers["X-PeachClub-Client"] = "web";
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    return fetch(base + path, options)
      .then(function (res) {
        if (res.status === 204) return null;
        return res.json().catch(function (error) {
          if (error instanceof SyntaxError) return null; // not JSON; anything else means the connection broke off
          throw error;
        }).then(function (data) {
          if (res.ok && data) return data;
          throw {
            code: (data && data.error && data.error.code) || codeForStatus(res.status),
            retryAfter: Number(res.headers.get("Retry-After")) || 0,
            details: (data && data.error && data.error.details) || null
          };
        });
      })
      .catch(function (error) {
        throw error && error.code && typeof error.code === "string" ? error : { code: "offline", retryAfter: 0 };
      })
      .finally(function () { clearTimeout(timer); });
  }

  return {
    get: function (path, timeoutMs) { return request("GET", path, undefined, timeoutMs); },
    post: function (path, body) { return request("POST", path, body); },
    patch: function (path, body) { return request("PATCH", path, body); },
    remove: function (path) { return request("DELETE", path); },
    message: message,
    /** A page visit, not a fetch: the browser goes on to Google or Meta. */
    startUrl: function (platform, params) {
      return base + "/auth/" + platform + "/start?" + new URLSearchParams(params).toString();
    },
    /** Only our own pages, whatever the answer says. */
    go: function (page) {
      window.location.assign(/^\/[a-z]/.test(page) ? page : "/login/");
    },
    /** After logging out: the Back button doesn't return to the page we leave. */
    leave: function () { window.location.replace("/login/"); }
  };
})();
