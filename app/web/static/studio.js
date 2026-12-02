function fallbackCopyText(text) {
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.left = "-9999px";
  textarea.style.top = "0";
  document.body.appendChild(textarea);
  textarea.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch (_err) {
    ok = false;
  }
  document.body.removeChild(textarea);
  return ok;
}

async function copyCaption(buttonEl, targetId) {
  const target = document.getElementById(targetId);
  if (!target) {
    return;
  }
  const text = target.innerText || target.textContent || "";
  const originalLabel = buttonEl.dataset.originalLabel || buttonEl.textContent;
  buttonEl.dataset.originalLabel = originalLabel;

  let copied = false;
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(text);
      copied = true;
    } catch (_err) {
      copied = fallbackCopyText(text);
    }
  } else {
    copied = fallbackCopyText(text);
  }

  buttonEl.textContent = copied ? "Kopyalandı ✓" : "Kopyalanamadı";
  window.setTimeout(() => {
    buttonEl.textContent = originalLabel;
  }, 2000);
}
