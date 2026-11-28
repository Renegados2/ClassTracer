// Teacher activity page: reorder levels and pick the Test by drag & drop
// (or with the ↑ ↓ / Test buttons). Every change is saved immediately.

const root = document.getElementById("level-order");
const list = document.getElementById("level-list");
const testZone = document.getElementById("test-zone");
const status = document.getElementById("order-status");
let dragged = null;

function csrfToken() {
  const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

function items(container) {
  return [...container.querySelectorAll(":scope > .sortable-item")];
}

function renumber() {
  items(list).forEach((item, i) => (item.querySelector(".position").textContent = `${i + 1}.`));
  items(testZone).forEach((item) => (item.querySelector(".position").textContent = "Test"));
  list.classList.toggle("is-empty", items(list).length === 0);
  testZone.classList.toggle("is-empty", items(testZone).length === 0);
}

async function save() {
  renumber();
  status.textContent = "Saving…";
  const body = {
    order: items(list).map((item) => Number(item.dataset.id)),
    test: items(testZone).length ? Number(items(testZone)[0].dataset.id) : null,
  };
  try {
    const response = await fetch(root.dataset.url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
      credentials: "same-origin",
      body: JSON.stringify(body),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || `error ${response.status}`);
    status.textContent = "Order saved.";
  } catch (error) {
    status.textContent = `Couldn't save the order: ${error.message}. Reload the page and try again.`;
  }
}

function placeInTest(item) {
  const current = items(testZone)[0];
  if (current && current !== item) list.append(current); // only one Test: the old one goes back
  testZone.append(item);
}

function insertionPoint(container, y) {
  return items(container).find((item) => {
    const rect = item.getBoundingClientRect();
    return item !== dragged && y < rect.top + rect.height / 2;
  });
}

for (const container of [list, testZone]) {
  container.addEventListener("dragover", (e) => {
    if (!dragged) return;
    e.preventDefault();
    container.classList.add("drop-target");
    if (container === list) {
      const before = insertionPoint(list, e.clientY);
      if (before) list.insertBefore(dragged, before);
      else list.append(dragged);
    }
  });
  container.addEventListener("dragleave", () => container.classList.remove("drop-target"));
  container.addEventListener("drop", (e) => {
    e.preventDefault();
    container.classList.remove("drop-target");
    if (container === testZone && dragged) placeInTest(dragged);
  });
}

root.addEventListener("dragstart", (e) => {
  dragged = e.target.closest(".sortable-item");
  if (!dragged) return;
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", dragged.dataset.id);
  requestAnimationFrame(() => dragged?.classList.add("dragging"));
});

root.addEventListener("dragend", () => {
  if (!dragged) return;
  dragged.classList.remove("dragging");
  dragged = null;
  save();
});

root.addEventListener("click", (e) => {
  const button = e.target.closest("button.icon");
  if (!button) return;
  const item = button.closest(".sortable-item");
  if (button.classList.contains("move-up")) {
    const previous = item.previousElementSibling;
    if (previous) item.parentElement.insertBefore(item, previous);
  } else if (button.classList.contains("move-down")) {
    const next = item.nextElementSibling;
    if (next) item.parentElement.insertBefore(next, item);
  } else if (button.classList.contains("toggle-test")) {
    if (item.parentElement === testZone) list.append(item);
    else placeInTest(item);
  }
  save();
  button.focus();
});

renumber();
