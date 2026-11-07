// Play buttons (templates/partials/play.html): their href opens Plex Web; on iPhone and iPad, when
// the Settings say so (data-app-on="ios"), open the Plex app instead (plex:// link). The desktop and
// Android apps open such links on their home screen.
(() => {
  const ua = navigator.userAgent;
  // iPadOS Safari presents itself as a Mac: tell them apart by the touch screen.
  const ios = /iPad|iPhone|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  const useApp = (on) => on === "ios" && ios;
  const apply = (root) => {
    for (const a of root.querySelectorAll("a.plex-play[data-app]")) {
      if (useApp(a.dataset.appOn)) {
        a.href = a.dataset.app;
        a.removeAttribute("target");
        a.title = a.title.replace("Play in Plex", "Play in the Plex app");
      }
      a.removeAttribute("data-app");
    }
  };
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => apply(document));
  } else {
    apply(document);
  }
  document.addEventListener("htmx:afterSettle", (e) => apply(e.target));
})();
