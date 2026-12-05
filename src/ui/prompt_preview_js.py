"""The prompt previews (Prompts tab, Prompt Profiles editor) are filled in again each time one is opened, and only then: settings on other
pages change what "With your current settings" and the model marked (yours) show. Gradio 4.28's Accordion has no event for being opened, so the page
clicks a hidden button inside the preview when its header opens it"""

PREVIEW_CLASS = "mantella-prompt-preview" # on the preview's Accordion
PREVIEW_OPENED_CLASS = "mantella-prompt-preview-opened" # on the hidden button whose click fills the preview in

PROMPT_PREVIEW_JS = r"""
(function () {
  if (window.__mantellaPromptPreviewInit) {
    return;
  }
  window.__mantellaPromptPreviewInit = true;
  document.addEventListener("click", function (event) {
    const header = event.target && event.target.closest ? event.target.closest("button.label-wrap") : null;
    const preview = header ? header.parentElement : null;
    if (!preview || !preview.classList.contains("%s")) {
      return;
    }
    setTimeout(function () { // The header shows it is open once this click has been handled
      if (header.classList.contains("open")) {
        const opened = preview.querySelector(".%s");
        if (opened) {
          opened.click();
        }
      }
    }, 0);
  }, true);
})();
""" % (PREVIEW_CLASS, PREVIEW_OPENED_CLASS)
