"""
=============================================================================
  WEBHOOK REGISTRATION HELPER
=============================================================================
  Run this ONCE after your Vercel project is deployed, to tell Telegram:
  "Send all bot updates to https://your-project.vercel.app/api/webhook"

  Usage:
    # 1. Set env vars locally (or put them in a .env file)
    export TELEGRAM_BOT_TOKEN="your-bot-token"
    export VERCEL_WEBHOOK_URL="https://your-project.vercel.app"

    # 2. Run the script
    python setup_webhook.py

    # Or pass them as arguments
    python setup_webhook.py --token "BOT_TOKEN" --url "https://your-project.vercel.app"

  You only need to run this ONCE per deployment URL.
  Re-run it if you change your Vercel project name (URL changes).
=============================================================================
"""

import argparse
import os
import sys
import requests


def set_webhook(token: str, webhook_url: str, secret: str = "") -> bool:
    """Tell Telegram to send updates to our webhook URL."""
    url = f"https://api.telegram.org/bot{token}/setWebhook"
    payload = {
        "url": f"{webhook_url.rstrip('/')}/api/webhook",
        "max_connections": 40,
        "allowed_updates": [
            "message",
            "edited_message",
            "callback_query",
            "inline_query",
            "chosen_inline_result",
        ],
    }
    if secret:
        payload["secret_token"] = secret

    resp = requests.post(url, json=payload, timeout=30)
    data = resp.json()

    if not resp.ok or not data.get("ok"):
        print(f"❌ Failed to set webhook: {data}")
        return False

    print(f"✅ Webhook set successfully!")
    print(f"   URL: {payload['url']}")
    print(f"   Response: {data.get('description', 'OK')}")
    return True


def get_webhook_info(token: str) -> dict:
    """Get current webhook status from Telegram."""
    url = f"https://api.telegram.org/bot{token}/getWebhookInfo"
    resp = requests.get(url, timeout=30)
    return resp.json()


def main():
    parser = argparse.ArgumentParser(description="Register Telegram webhook URL")
    parser.add_argument("--token", default=os.environ.get("TELEGRAM_BOT_TOKEN"),
                        help="Telegram bot token (or set TELEGRAM_BOT_TOKEN env var)")
    parser.add_argument("--url", default=os.environ.get("VERCEL_WEBHOOK_URL"),
                        help="Vercel project URL, e.g. https://my-bot.vercel.app (or set VERCEL_WEBHOOK_URL env var)")
    parser.add_argument("--info", action="store_true",
                        help="Just show current webhook info and exit")
    args = parser.parse_args()

    if not args.token:
        print("❌ Bot token required.")
        print("   Set TELEGRAM_BOT_TOKEN env var or pass --token.")
        sys.exit(1)

    if args.info:
        info = get_webhook_info(args.token)
        print(json_pretty(info))
        return

    if not args.url:
        print("❌ Vercel URL required.")
        print("   Set VERCEL_WEBHOOK_URL env var or pass --url.")
        print("   Example: https://your-project.vercel.app")
        sys.exit(1)

    # Remove trailing slash and any /api/webhook suffix the user might have added
    clean_url = args.url.rstrip("/")
    if clean_url.endswith("/api/webhook"):
        clean_url = clean_url[: -len("/api/webhook")]

    print(f"\n🔗 Registering webhook…")
    print(f"   Bot token: {args.token[:8]}…{args.token[-4:]}")
    print(f"   Webhook URL: {clean_url}/api/webhook\n")

    if set_webhook(args.token, clean_url):
        print("\n📋 Current webhook status:")
        info = get_webhook_info(args.token)
        if info.get("ok"):
            result = info["result"]
            print(f"   URL: {result.get('url', '(none)')}")
            print(f"   Pending update count: {result.get('pending_update_count', 0)}")
            if result.get("last_error_message"):
                print(f"   ⚠️  Last error: {result.get('last_error_message')}")
        print("\n✅ Done! Send /start to your bot in Telegram to test.")


def json_pretty(data):
    import json
    return json.dumps(data, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
