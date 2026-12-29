/* Home · What you get. The accordion itself is plain <details name>, and works without this file. This opens the section
   a link points at (/#nutrition), keeps the tapped heading on screen when a longer section above it closes, and keeps one
   open at a time in browsers that don't know <details name>. */
(() => {
  const all = [...document.querySelectorAll("details.p12-feature")];
  const only = (one) => all.forEach((d) => { if (d !== one) d.open = false; });
  const fromLink = () => {
    const one = all.find((d) => "#" + d.id === location.hash);
    if (!one) return;
    only(one);
    one.open = true;
    one.scrollIntoView();
  };
  all.forEach((d) => d.querySelector("summary").addEventListener("click", () => requestAnimationFrame(() => {
    if (!d.open) return;
    only(d);
    if (d.getBoundingClientRect().top < 0) d.scrollIntoView();
  })));
  addEventListener("hashchange", fromLink);
  fromLink();
})();
