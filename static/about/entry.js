(() => {
  "use strict";
  // Links sent before the app moved used the root URL. Forward only the
  // recovery fields and keep them out of requests to the new app path.
  const app = document.currentScript.dataset.appUrl;
  const url = new URL(location.href);
  const fragment = new URLSearchParams(url.hash.slice(1));
  const hasReset = params => params.has("reset_uid") || params.has("reset_token");
  const reset = hasReset(fragment) ? fragment : url.searchParams;
  if (hasReset(reset)) {
    const fields = new URLSearchParams();
    for (const key of ["reset_uid", "reset_token"]) {
      if (reset.has(key)) fields.set(key, reset.get(key));
    }
    history.replaceState(null, "", url.pathname);
    location.replace(app + "#" + fields);
  } else if (!url.hash && (navigator.standalone || matchMedia("(display-mode: standalone)").matches)) {
    // Already-installed copies may still have "/" as their launch URL.
    location.replace(app);
  }
})();
