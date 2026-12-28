/* Print buttons. Hidden without JavaScript, where the browser's own Print does the same. */
document.querySelectorAll("[data-p12-print]").forEach((b) => {
  b.hidden = false;
  b.addEventListener("click", () => window.print());
});
