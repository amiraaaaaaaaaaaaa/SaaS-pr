// "Copy" buttons: <button data-copy="text to copy">
document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-copy]");
  if (!button) return;
  const label = button.dataset.label || button.textContent;
  button.dataset.label = label;
  try {
    await navigator.clipboard.writeText(button.dataset.copy);
    button.textContent = "Copied";
  } catch {
    // Old browsers and http:// pages do not allow it. Show the text instead.
    window.prompt("Copy this link:", button.dataset.copy);
  }
  setTimeout(() => { button.textContent = label; }, 1500);
});

// Send each form once. A second press while the page loads would use a
// one-time link twice, and the person would see an error after a success.
document.addEventListener("submit", (event) => {
  const form = event.target;
  if (form.dataset.sent) { event.preventDefault(); return; }
  form.dataset.sent = "yes";
});
// The Back button can bring back the old page, so let its forms work again.
window.addEventListener("pageshow", () => {
  document.querySelectorAll("form[data-sent]").forEach((form) => { delete form.dataset.sent; });
});
