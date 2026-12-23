/* First-paint theme hint. Runs in <head> before the stylesheet so a saved
   skin never flashes the default shell. The authoritative value still comes
   from settings.json via /api/bootstrap. */
(function () {
  var theme = "dark";
  try {
    var cached = window.localStorage.getItem("tela-theme");
    if (cached === "light" || cached === "dark" || cached === "cyber") theme = cached;
  } catch (error) {
    /* localStorage unavailable: keep the dark default */
  }
  var root = document.documentElement;
  root.setAttribute("data-theme", theme);
  var scheme = theme === "light" ? "light" : "dark";
  root.style.colorScheme = scheme;
  var metaScheme = document.querySelector('meta[name="color-scheme"]');
  if (metaScheme) metaScheme.setAttribute("content", scheme);
  var metaColor = document.querySelector('meta[name="theme-color"]');
  if (metaColor) {
    metaColor.setAttribute(
      "content",
      theme === "light" ? "#f3efe6" : theme === "cyber" ? "#070a14" : "#0b0e14",
    );
  }
})();
