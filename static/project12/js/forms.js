/* Project12 · small helpers for plain forms. Every form also works without this file.
   data-p12-auto: a choice sends the form at once. A date typed with a keyboard waits for Enter.
   data-p12-if="field": shown while that field is `data-is`, or a day before `data-before`. */
(() => {
  document.querySelectorAll("form[data-p12-auto]").forEach((form) => {
    const date = form.querySelector("input[type=date]");
    let typed = false;
    if (date) {
      date.addEventListener("keydown", (e) => {
        if (["Tab", "Enter", "Escape", "Shift"].includes(e.key)) return;
        typed = true;
        date.classList.add("is-typed");  // it lies over its label, unseen, until somebody types in it
      });
      date.addEventListener("pointerdown", () => { typed = false; });
      date.addEventListener("click", () => { try { date.showPicker(); } catch { /* the browser opens its own */ } });
    }
    form.addEventListener("change", () => { if (!typed && form.checkValidity()) form.submit(); });
  });

  document.querySelectorAll("[data-p12-if]").forEach((part) => {
    const field = part.closest("form").elements[part.dataset.p12If];
    const show = () => { part.hidden = part.dataset.is ? field.value !== part.dataset.is : !field.value || field.value >= part.dataset.before; };
    field.addEventListener("change", show);
    show();
  });
  // Coming back with the browser's Back button must show the day of the page, not the one that was chosen last.
  addEventListener("pageshow", (e) => { if (e.persisted) document.querySelectorAll("form[data-p12-auto]").forEach((f) => f.reset()); });
})();
