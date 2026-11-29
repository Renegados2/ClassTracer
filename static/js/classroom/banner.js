// The teacher's live banner on the game screen: the newest announcement for this student.
//
// Live updates reuse the help channel (/ws/help/): we send {"announcements": activityId} and
// get {"kind": "announcement"} pings, then refetch over HTTP (pings never carry the text).
// Without WebSockets (e.g. `manage.py runserver`) we poll. textContent only, never innerHTML.

const SAFETY_POLL_SECONDS = 60;
const MIN_POLL_SECONDS = 15;
const RECONNECT_MS = 5000;

const root = document.getElementById("class-banner");
if (root) start(root);

function start(root) {
  const { url, activity, realtime, wsPath } = root.dataset;
  const activityId = Number(activity);
  const pollSeconds = Math.max(MIN_POLL_SECONDS, Number(root.dataset.pollSeconds) || 0);
  const storageKey = `classtracer:announcement-dismissed:activity:${activityId}`;
  const text = root.querySelector("[data-banner-text]");
  const meta = root.querySelector("[data-banner-meta]");
  let shownId = null;
  let timer = null;

  root.querySelector("[data-banner-dismiss]").addEventListener("click", () => {
    if (shownId != null) localStorage.setItem(storageKey, String(shownId));
    root.hidden = true;
  });

  async function refresh() {
    let data;
    try {
      const response = await fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } });
      if (!response.ok) return;
      data = await response.json();
    } catch {
      return; // offline for a moment: the next poll or ping tries again
    }
    const dismissed = Number(localStorage.getItem(storageKey) || 0);
    const newest = (data.announcements || [])[0];
    if (!newest || newest.id <= dismissed) {
      root.hidden = true;
      shownId = null;
      return;
    }
    shownId = newest.id;
    text.textContent = newest.body;
    const to = newest.audience === "group" ? `to ${newest.group}` : "to the class";
    meta.textContent = `${newest.author}, ${to}`;
    root.hidden = false;
  }

  const poll = (seconds) => {
    clearInterval(timer);
    timer = setInterval(refresh, seconds * 1000);
  };

  function connect() {
    if (realtime !== "channels" || !("WebSocket" in window)) return;
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    let socket;
    try {
      socket = new WebSocket(`${scheme}://${location.host}${wsPath || "/ws/help/"}`);
    } catch {
      return;
    }
    let connected = false;
    socket.addEventListener("open", () => {
      connected = true;
      socket.send(JSON.stringify({ announcements: activityId }));
      poll(SAFETY_POLL_SECONDS);
      refresh();
    });
    socket.addEventListener("message", (event) => {
      let data;
      try {
        data = JSON.parse(event.data);
      } catch {
        return;
      }
      if (data.kind === "announcement" && data.activity_id === activityId) refresh();
    });
    socket.addEventListener("close", () => {
      poll(pollSeconds);
      if (connected) setTimeout(connect, RECONNECT_MS);
    });
  }

  poll(pollSeconds);
  refresh();
  connect();
}
