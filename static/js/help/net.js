// JSON over fetch for the help endpoints. Resolves to {ok, status, data}; never throws on HTTP errors.

function csrfToken() {
  const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

async function call(url, options) {
  try {
    const response = await fetch(url, { credentials: "same-origin", ...options });
    const data = await response.json().catch(() => ({}));
    return { ok: response.ok, status: response.status, data };
  } catch (error) {
    return { ok: false, status: 0, data: { detail: "Can't reach the server." } };
  }
}

export const getJSON = (url) => call(url, { headers: { Accept: "application/json" } });

export const postJSON = (url, payload = {}) =>
  call(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
    body: JSON.stringify(payload),
  });
