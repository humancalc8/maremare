(function () {
  "use strict";
  var deferredPrompt = null;
  var installButtons = document.querySelectorAll("[data-pwa-install]");
  function isInstalled() {
    return navigator.standalone === true ||
      Boolean(window.matchMedia && window.matchMedia("(display-mode: standalone)").matches);
  }
  function hideInstallButtons() {
    Array.prototype.forEach.call(installButtons, function (button) { button.hidden = true; });
  }

  if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost")) {
    navigator.serviceWorker.register("/service-worker.js", { scope: "/" })
      .catch(function (error) { console.error("Could not register the POS offline fallback.", error); });
  }

  window.addEventListener("beforeinstallprompt", function (event) {
    event.preventDefault();
    if (isInstalled()) {
      deferredPrompt = null;
      hideInstallButtons();
      return;
    }
    deferredPrompt = event;
    Array.prototype.forEach.call(installButtons, function (button) { button.hidden = false; });
  });

  window.addEventListener("appinstalled", function () {
    deferredPrompt = null;
    hideInstallButtons();
  });

  Array.prototype.forEach.call(installButtons, function (button) {
    button.addEventListener("click", function () {
      if (!deferredPrompt || isInstalled()) {
        hideInstallButtons();
        return;
      }
      deferredPrompt.prompt();
      deferredPrompt.userChoice.then(function () {
        deferredPrompt = null;
        hideInstallButtons();
      });
    });
  });

  if (isInstalled()) hideInstallButtons();
})();
