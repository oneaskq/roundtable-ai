(() => {
  if (!window.isSecureContext || !("serviceWorker" in navigator)) return;
  const worker = document.currentScript.dataset.worker;
  // Browsers can disable workers in private windows. The ordinary site still works.
  navigator.serviceWorker.register(worker).catch(() => {});
})();
