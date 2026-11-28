// Tells the page when to refetch help data.
//
// realtime === "channels": open a WebSocket to wsPath. Each server event calls onPing(event);
// a slow safety poll (every 30 s) covers anything missed. If the socket can't connect
// (e.g. under `manage.py runserver`, which has no WebSockets) or drops, fall back to
// polling every pollSeconds. realtime === "polling": poll only.

const SAFETY_POLL_SECONDS = 30;
const RECONNECT_MS = 5000;

export function createLive({ realtime, wsPath = "/ws/help/", pollSeconds = 4, onPing }) {
  let socket = null;
  let connected = false;
  let timer = null;
  const followed = new Set();

  const poll = (seconds) => {
    clearInterval(timer);
    timer = setInterval(() => onPing({ kind: "poll" }), seconds * 1000);
  };

  const send = (message) => {
    if (connected) socket.send(JSON.stringify(message));
  };

  function connect() {
    if (realtime !== "channels" || !("WebSocket" in window)) return;
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    try {
      socket = new WebSocket(`${scheme}://${location.host}${wsPath}`);
    } catch {
      return;
    }
    socket.addEventListener("open", () => {
      connected = true;
      poll(SAFETY_POLL_SECONDS);
      for (const id of followed) send({ subscribe: id });
      onPing({ kind: "connected" });
    });
    socket.addEventListener("message", (event) => {
      let data;
      try {
        data = JSON.parse(event.data);
      } catch {
        return;
      }
      if (data.kind) onPing(data);
    });
    socket.addEventListener("close", () => {
      const wasConnected = connected;
      connected = false;
      socket = null;
      poll(pollSeconds);
      if (wasConnected) setTimeout(connect, RECONNECT_MS); // it worked before: try again
    });
  }

  poll(pollSeconds); // until (and unless) the socket opens
  connect();

  return {
    follow(requestId) {
      if (followed.has(requestId)) return;
      followed.add(requestId);
      send({ subscribe: requestId });
    },
    get mode() {
      return connected ? "live" : "polling";
    },
  };
}
