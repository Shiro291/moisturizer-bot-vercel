# Moisturizer Bot — Vercel Edition

This is a serverless-friendly version of the Telegram bot, configured for **Vercel** (no credit card needed, free tier is enough).

The bot uses **webhook mode** instead of long polling: Telegram sends each update to your Vercel URL as an HTTP POST, and the bot processes it instantly.

---

## What's in this folder

```
moisturizer-bot-vercel/
├── api/
│   └── webhook.py          ← Vercel entry point (Telegram sends updates here)
├── bot_core.py             ← The bot logic (all commands, handlers)
├── storage.py              ← Supabase storage backend
├── maps/*.json             ← Pre-scraped form maps (auto-seeded to Supabase)
├── configs/*.json          ← Pre-saved form configs (auto-seeded to Supabase)
├── setup_webhook.py        ← One-time helper: tells Telegram where to send updates
├── requirements.txt
├── vercel.json
├── supabase_setup.sql      ← Run this once in Supabase SQL Editor
└── .gitignore
```

---

## Deploy Steps (total time: ~10 minutes)

### Step 1 — Set up the Supabase table (one-time, 1 minute)

1. Open: https://supabase.com/dashboard/project/osizaxlyxcqrxhvvoxnt/sql/new
2. Open `supabase_setup.sql` from this folder, copy ALL of it, paste into the SQL editor.
3. Click **Run**. You should see "Success. No rows returned."
4. Done. The table `bot_data` now exists.

### Step 2 — Push this folder to GitHub (3 minutes)

```bash
cd moisturizer-bot-vercel
git init
git add .
git commit -m "Vercel bot"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/moisturizer-bot.git
git push -u origin main
```

If you already pushed the old `moisturizer-bot` repo, just delete its contents on GitHub (or use a new repo name like `moisturizer-bot-vercel`).

### Step 3 — Import to Vercel (2 minutes, no credit card)

1. Go to https://vercel.com → Sign up / Log in with GitHub
2. Click **Add New…** → **Project**
3. Find your `moisturizer-bot` repo → click **Import**
4. Vercel auto-detects Python from `requirements.txt`. Don't change framework preset.
5. **Before clicking Deploy**, expand **Environment Variables** and add these four:

| Name | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | (your bot token from @BotFather) |
| `SUPABASE_URL` | `https://osizaxlyxcqrxhvvoxnt.supabase.co` |
| `SUPABASE_KEY` | (your service_role key from Supabase → Settings → API → "service_role" → Reveal) |
| `TZ` | `Asia/Jakarta` |

6. Click **Deploy**. Wait ~1-2 minutes for the first build.
7. When done, Vercel gives you a URL like `https://moisturizer-bot-xxxx.vercel.app`. Copy it.

### Step 4 — Tell Telegram to use the webhook (30 seconds, one-time)

You only need to do this ONCE per Vercel URL.

**Option A — Run the script locally:**

```bash
cd moisturizer-bot-vercel
pip install requests
python setup_webhook.py --token "YOUR_BOT_TOKEN" --url "https://moisturizer-bot-xxxx.vercel.app"
```

**Option B — Use curl (no install needed):**

```bash
curl -s "https://api.telegram.org/botYOUR_BOT_TOKEN/setWebhook?url=https://moisturizer-bot-xxxx.vercel.app/api/webhook"
```

Replace `YOUR_BOT_TOKEN` with your actual token (no spaces, no quotes around the URL).

You should see: `{"ok":true,"result":true,"description":"Webhook was set"}`

### Step 5 — Test it!

Open Telegram, send `/start` to your bot. You should get a reply within 2-3 seconds.

If nothing happens, see **Troubleshooting** below.

---

## How webhook mode works

```
User sends /start to bot in Telegram
            │
            ▼
Telegram servers POST the update to your Vercel URL
            │
            ▼
Vercel invokes /api/webhook.py (cold start: ~2-5s, warm: <100ms)
            │
            ▼
api/webhook.py calls bot_core.get_application()
            │
            ▼
Application processes the update (calls cmd_start handler)
            │
            ▼
Handler sends a reply via the Telegram Bot API
            │
            ▼
User sees the reply
```

---

## Troubleshooting

### Bot doesn't respond to /start

1. **Check Vercel deployment succeeded**: Go to your Vercel dashboard → Project → Deployments. The latest deployment should say "Ready".
2. **Check the webhook is set**: Open this URL in your browser:
   ```
   https://api.telegram.org/botYOUR_BOT_TOKEN/getWebhookInfo
   ```
   You should see `"url":"https://moisturizer-bot-xxxx.vercel.app/api/webhook"`. If `url` is empty, re-run Step 4.

3. **Check for errors**: In the same `getWebhookInfo` response, look at `last_error_message`. Common ones:
   - `"Wrong response from the webhook: 500"` → there's a Python error. Check Vercel logs (Dashboard → Project → Logs).
   - `"Connection refused"` → Vercel URL is wrong. Re-do Step 4.

4. **Check Vercel function logs**: Vercel Dashboard → your project → **Logs** tab. Look for red error lines.

### Bot responds slowly (3-5s)

That's normal on the free tier. First request after idle time triggers a cold start. Subsequent requests within ~5 minutes are fast (<200ms).

### Commands like /addform or /submit time out

Vercel's free Hobby plan has a **10-second timeout** per serverless function invocation. Form scraping or submission that takes longer than that will fail.

If you hit this often, you have two options:
- Upgrade to Vercel Pro ($20/month, 60s timeout) — but you said no credit card.
- Move slow operations (form scraping/submission) to a background worker (more complex — ask me).

For most Google Forms, scraping + submission completes in 2-4 seconds, so this is rarely an issue.

### Form data is missing after a deploy

The bot uses Supabase for ALL persistent data (maps, configs, timezone). Vercel's filesystem is read-only. As long as `SUPABASE_URL` and `SUPABASE_KEY` are set, your data persists across deploys and is shared across all serverless instances.

If data seems missing:
1. Check Vercel env vars are set correctly.
2. Check the Supabase table exists (run `supabase_setup.sql` from Step 1).
3. Check Vercel logs for Supabase connection errors.

### Want to switch back to long polling (e.g. for local testing)

The original `bot.py` is still preserved in the source zip. Run it locally:
```bash
pip install -r requirements.txt
python bot.py
```

But don't run both webhook mode and polling mode at the same time — they'll fight over updates.

---

## Removing the webhook (if you want to switch back to polling)

```bash
curl -s "https://api.telegram.org/botYOUR_BOT_TOKEN/deleteWebhook"
```

After this, the bot will stop receiving updates until you start it in polling mode locally.

---

## Need to update the bot code?

1. Edit `bot_core.py` locally
2. Push to GitHub
3. Vercel auto-redeploys (takes ~1 minute)
4. The webhook URL stays the same — no need to re-run `setup_webhook.py`

---

## Cost

- **Vercel Hobby**: Free, no credit card. 100 GB-hours of serverless function execution per month. A bot receiving 1000 messages/day uses ~0.1% of this.
- **Supabase Free**: 500 MB database, no credit card.
- **Telegram Bot API**: Free, no limits for normal usage.

Total monthly cost: **$0**.
