/* Meta sends people here with ?code=... after they asked it to have their data deleted: show how far that is. */
(function () {
  "use strict";

  var code = new URLSearchParams(window.location.search).get("code");
  if (!code) return;
  var box = document.getElementById("deletion-status");

  function day(iso) {
    return new Date(iso + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric" });
  }

  function show(text) {
    box.textContent = text;
    box.hidden = false;
  }

  show("Looking up your request...");
  window.PeachApi.get("/webhooks/meta/deletion-status/" + encodeURIComponent(code)).then(function (request) {
    show(request.status === "done"
      ? "Your data was deleted on " + day(request.done_on) + ". Confirmation code: " + code
      : "We received your request on " + day(request.received_on) + ". Everything we collected from the account " +
        "is erased within 7 days of that. Confirmation code: " + code);
  }, function (error) {
    show(error.code === "not_found" || error.code === "validation_error"
      ? "We don't know this confirmation code. Please check the link, or email peachclub.in@gmail.com."
      : window.PeachApi.message(error.code));
  });
})();
