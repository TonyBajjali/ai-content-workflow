"""Starts the web pages, the workflow API and the delivery of calls to n8n in one process."""
import asyncio
import logging

import httpx
import uvicorn

from . import web, workflow_api
from .settings import DATA_DIR, INTERNAL_PORT, PUBLIC_PORT
from .store import Store

log = logging.getLogger("uvicorn.error")


async def deliver(store: Store, client: httpx.AsyncClient):
    """Send the waiting calls once. A failed call is tried again later."""
    for call in await asyncio.to_thread(store.due_calls):
        try:
            answer = await client.post(call["url"], json={"run_id": call["run_id"]})
            delivered = answer.is_success
        except httpx.HTTPError:
            delivered = False
        await asyncio.to_thread(store.call_finished, call, delivered)


async def deliver_forever(store):
    async with httpx.AsyncClient(timeout=30, trust_env=False) as client:
        while True:
            try:
                await deliver(store, client)
                await asyncio.to_thread(store.close_stalled)
            except Exception:
                log.exception("Delivery to n8n failed")
            await asyncio.sleep(0.5)


async def main():
    store, package_dir = Store(DATA_DIR), DATA_DIR / "packages"
    servers = [uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, access_log=False, server_header=False))
               for app, port in ((web.create(store, package_dir), PUBLIC_PORT),
                                 (workflow_api.create(store, package_dir), INTERNAL_PORT))]
    delivery = asyncio.create_task(deliver_forever(store))
    # When one server stops, stop the other one too.
    await asyncio.wait([asyncio.create_task(s.serve()) for s in servers], return_when=asyncio.FIRST_COMPLETED)
    for server in servers:
        server.should_exit = True
    delivery.cancel()


if __name__ == "__main__":
    asyncio.run(main())
