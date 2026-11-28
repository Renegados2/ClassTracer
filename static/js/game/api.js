function csrfToken() {
  const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

async function post(url, payload, okStatuses = []) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
    credentials: "same-origin",
    body: JSON.stringify(payload),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok && !okStatuses.includes(response.status)) {
    throw new Error(data.detail || `Server error (${response.status})`);
  }
  return data;
}

// payload: {program, view, elapsed_ms, code?}
export function runProgram(url, payload) {
  return post(url, payload);
}

// {to: "python", program} -> {code, lines}
// {to: "blocks", code}    -> {program, lines} or {error: {message, line}} (HTTP 422)
export function convert(url, payload) {
  return post(url, payload, [422]);
}
