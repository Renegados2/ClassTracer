/* Auth screens keep Django's rendered fields exactly as they are; this file only adds
   the visible, pixel-styled placeholder text. Names, values and submission are untouched. */
(function () {
  "use strict";

  const placeholders = {
    username: "Username",
    first_name: "First name",
    last_name: "Last name",
    password: "Password",
    password1: "Password",
    password2: "Confirm password",
  };

  document.querySelectorAll(".auth-form input").forEach(function (input) {
    if (input.type !== "hidden" && !input.placeholder) {
      input.placeholder = placeholders[input.name] || input.name.replace(/_/g, " ");
    }
  });
})();
