"""
=============================================================================
  VERCEL WEBHOOK ENTRY POINT
=============================================================================
  Vercel's Python runtime looks for a class named `handler` that extends
  BaseHTTPRequestHandler in each .py file under /api/.

  Telegram sends updates as POST requests to /api/webhook.
  We deserialize the update and pass it to the python-telegram-bot
  Application via `process_update()`. The Application is built lazily
  on the first request (cold start) and cached for warm calls.

  GET requests return a simple status page — useful for sanity checks.
=============================================================================
"""

import json
import asyncio
import logging
import traceback
from http.server import BaseHTTPRequestHandler

# bot_core lives at the project root (one level up from /api/).
# Vercel's Python runtime adds the project root to sys.path automatically,
# so this import works both in Vercel and when running locally.
from bot_core import get_initialized_application

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


async def _process_update_async(update_data: dict):
    """Async helper: initialize the app (if needed) and process the update."""
    app = await get_initialized_application()
    from telegram import Update
    update = Update.de_json(update_data, app.bot)
    await app.process_update(update)


class handler(BaseHTTPRequestHandler):
    """Vercel serverless handler — receives Telegram webhook updates."""

    def do_POST(self):
        try:
            content_length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_length).decode("utf-8") if content_length else ""

            if not body:
                self._respond(200, "OK")
                return

            update_data = json.loads(body)

            # Run the async processing in a fresh event loop.
            # We create a NEW loop per request because Vercel may run
            # each invocation in its own thread, and asyncio loops are
            # not thread-safe. The loop is closed automatically when
            # run_until_complete() finishes (well, almost — see cleanup below).
            loop = asyncio.new_event_loop()
            try:
                asyncio.set_event_loop(loop)
                loop.run_until_complete(_process_update_async(update_data))
            finally:
                loop.close()

            self._respond(200, "OK")

        except Exception as exc:
            # Log the full traceback for debugging — Vercel shows this in
            # the function logs (Dashboard → Project → Logs).
            logger.error("Webhook error:\n%s", traceback.format_exc())
            # Still return 200 to Telegram — otherwise Telegram will retry
            # the same update forever (which can cause duplicate replies).
            self._respond(200, "ERROR-LOGGED")

    def do_GET(self):
        """Simple status endpoint for sanity checks."""
        try:
            # For GET we just need to know if the app builds — no need to
            # fully initialize it (which would call the Telegram API).
            from bot_core import get_application
            app = get_application()
            bot_username = app.bot.username if app.bot else "unknown"
            body = (
                "OK — Moisturizer Bot (Vercel webhook mode)\n"
                f"Bot username (from token): @{bot_username}\n"
                "Webhook endpoint: POST /api/webhook\n"
            )
            self._respond(200, body)
        except Exception as exc:
            self._respond(500, f"Bot not initialized: {exc}")

    def _respond(self, status: int, body: str):
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def log_message(self, fmt, *args):
        # Forward to the python logger so it appears in Vercel logs.
        logger.info(fmt, *args)
