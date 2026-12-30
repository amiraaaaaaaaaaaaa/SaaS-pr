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
