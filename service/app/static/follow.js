// Reloads a run page when its state changes on the server.
const { run, state } = document.currentScript.dataset;
setInterval(async () => {
  try {
    const answer = await fetch(`/runs/${run}/state`);
    if (answer.ok && (await answer.json()).state !== state) location.reload();
  } catch { /* The server may be restarting. Try again at the next interval. */ }
}, 1000);
