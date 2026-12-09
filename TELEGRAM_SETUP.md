# Telegram daily posts: setup (about 10 minutes, one time)

Every day at 8:00 AM India time, the site posts to your Telegram channel:
1. **5 quiz polls** on current affairs. Readers tap an answer and see the right one and a short explanation.
2. **One news message**: "📰 Today's must-know news", 5 headlines in English and Hindi, plus the app link.

It is free and uses no AI. Only you can do the steps below, because they need your Telegram and GitHub accounts.

## Step 1: Make the bot (in Telegram)
1. In Telegram, search **@BotFather** (it has a blue tick) and open it.
2. Send `/newbot`.
3. Give it a name, for example `SSC Plan Free`.
4. Give it a username that ends in `bot`, for example `sscplanfree_bot`.
5. BotFather replies with a **token**. It looks like `123456789:AAE...xyz`. Copy it and keep it secret, like a password.

## Step 2: Make the channel
1. In Telegram, tap the pencil (or ☰) and choose **New Channel**.
2. Name it, for example `SSC CGL Free Plan`.
3. Choose **Public** and set a link, for example `t.me/sscplanfree`. Your channel id is then `@sscplanfree`.

## Step 3: Make the bot an admin of the channel
1. Open the channel, then tap its name and choose **Administrators** and then **Add Admin**.
2. Search the bot's username (for example `sscplanfree_bot`) and add it.
3. Keep **Post Messages** switched on, then save.

## Step 4: Add the two secrets on GitHub
1. Open the site's repository on GitHub, then go to **Settings**, **Secrets and variables**, **Actions**.
2. Click **New repository secret** and add these two:

| Name | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | the token from Step 1 |
| `TELEGRAM_CHANNEL` | your channel id with `@`, for example `@sscplanfree` |

## Step 5: Try it once
1. In the repository, open **Actions** and choose **Telegram daily post**.
2. Click **Run workflow**. Tick **dry_run** first if you only want to see the text in the log without posting.
3. Run it again without ticks to post for real. Check your channel.

After that it runs by itself every morning. If the secrets are missing, it just skips quietly.

## Good to know
- It never posts the same quiz question twice. The list of posted questions is saved in `data/tg_posted.json`.
- If you run it again on the same day it skips, so the channel gets no doubles. Tick **force** to post again on purpose.
- Questions that are too long for Telegram (question over 300 letters, an option over 100, explanation over 200) are skipped.
- Lost the token, or think someone saw it? Send `/revoke` to @BotFather, then put the new token in the GitHub secret.
