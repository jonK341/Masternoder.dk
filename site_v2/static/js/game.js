(() => {
  const game = document.getElementById("node-builder");
  if (!game) return;

  const button = document.getElementById("game-click");
  const message = document.getElementById("game-message");
  const csrf = game.querySelector("[name=csrfmiddlewaretoken]").value;
  const state = { session: null, sequence: 0, pendingClicks: 0, batch: null, busy: false };

  function id() {
    if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID();
    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (char) => {
      const random = Math.random() * 16 | 0;
      return (char === "x" ? random : (random & 3 | 8)).toString(16);
    });
  }

  async function post(url, values) {
    const body = new URLSearchParams({ ...values, csrfmiddlewaretoken: csrf });
    const response = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8" },
      body,
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Game request failed.");
    return payload;
  }

  function updateStatus(status) {
    document.getElementById("game-balance").textContent = status.balance;
    document.getElementById("game-xp").textContent = status.xp;
    document.getElementById("game-daily").textContent = status.daily_points;
  }

  async function submitBatch() {
    if (state.busy || !state.session) return;
    if (!state.batch && state.pendingClicks) {
      state.sequence += 1;
      state.batch = {
        request_id: id(),
        session_id: state.session,
        sequence: state.sequence,
        clicks: state.pendingClicks,
      };
      state.pendingClicks = 0;
    }
    if (!state.batch) return;

    state.busy = true;
    try {
      const result = await post(game.dataset.claimUrl, state.batch);
      updateStatus(result.status);
      message.textContent = `Accepted ${result.accepted_clicks} clicks; +${result.points_awarded} points.`;
      state.batch = null;
    } catch (error) {
      message.textContent = error.message;
    } finally {
      state.busy = false;
    }
  }

  button.addEventListener("click", () => {
    state.pendingClicks += 1;
  });
  window.setInterval(submitBatch, 1000);

  post(game.dataset.startUrl, {})
    .then((result) => {
      state.session = result.session_id;
      state.sequence = result.sequence;
      button.disabled = false;
      button.textContent = "Build node";
      message.textContent = "Click to build; rewards are claimed in server-validated batches.";
    })
    .catch((error) => {
      message.textContent = error.message;
    });
})();
