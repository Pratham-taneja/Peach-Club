/* "Join the club" button on the landing page: opens a small dialog that asks whether the visitor is a brand or a
   creator. "I'm a creator" is a plain link to the sign-in page (login/); "I'm a brand" opens the Google Form in a
   new tab and closes the dialog. Kept in its own file because the site's Content-Security-Policy blocks inline
   scripts. */
(function () {
  var dialog = document.getElementById('pc-choose');
  var openBtn = document.getElementById('join-btn');
  if (!dialog || !openBtn) return;

  // Very old browsers without <dialog>: send everyone to sign-in rather than show a broken popup.
  if (typeof dialog.showModal !== 'function') {
    openBtn.addEventListener('click', function () { window.location.href = 'login/'; });
    return;
  }

  openBtn.addEventListener('click', function () { dialog.showModal(); });

  // Close buttons and the brand link (the link still opens its new tab after the dialog closes).
  Array.prototype.forEach.call(dialog.querySelectorAll('[data-choose-close]'), function (el) {
    el.addEventListener('click', function () { dialog.close(); });
  });

  // A click on the dimmed backdrop (outside the card) closes it too. Escape is handled by the browser.
  dialog.addEventListener('click', function (event) {
    if (event.target === dialog) dialog.close();
  });

  dialog.addEventListener('close', function () { openBtn.focus({ preventScroll: true }); });
})();
