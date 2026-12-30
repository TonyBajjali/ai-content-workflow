// Health check: n8n is ready when its database works and it knows the webhook of the content workflow.
// Its own readiness address does not say anything about the webhook.
const get = path => fetch(`http://127.0.0.1:5678${path}`);

(async () => {
  const ready = await get("/healthz/readiness");
  const webhook = await (await get("/webhook/new-brief")).text();  // Expects POST, so GET starts nothing
  process.exit(ready.ok && webhook.includes("not registered for GET requests") ? 0 : 1);
})().catch(() => process.exit(1));
