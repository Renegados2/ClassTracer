// Level editor (templates/teach/level_form.html): show only the selected mode's settings.
// Without JS every mode's fieldset stays as the server rendered it (the selected one shown).

const select = document.getElementById("id_mode");
const sections = [...document.querySelectorAll(".mode-config[data-mode]")];

function show() {
  for (const section of sections) {
    const active = section.dataset.mode === (select.value || "default");
    section.hidden = !active;
    // Hidden settings are ignored on save; disabling them keeps the browser's checks out of the way.
    for (const field of section.querySelectorAll("input, select, textarea")) field.disabled = !active;
  }
}

if (select) {
  select.addEventListener("change", show);
  show();
}
