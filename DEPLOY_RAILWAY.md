# Deploy on Railway

Two services in one project:

| Service | Source | Runs | Volume |
|---|---|---|---|
| `waha` | Docker image | always | `/app/.sessions` (WhatsApp login) |
| `jobbot` | your GitHub repo | on a schedule | `/data` (posted-job history) |

Two volumes need more than the Free plan (Free allows one per project), so use Hobby or Trial.

## 1. Push the bot to GitHub
Use a **private** repo, with `Dockerfile` at its root.

```bash
cd uganda-job-bot
git init && git add . && git commit -m "Uganda job bot"
gh repo create uganda-job-bot --private --source=. --push
```

`.gitignore` already excludes `.env` and the database.

## 2. Create the WAHA service
1. Railway dashboard: **New Project** > **Empty Project**.
2. **Create** > **Docker Image** > `devlikeapro/waha:noweb`.
3. Name the service exactly `waha` (this sets its private hostname).
4. Right-click the service > **Attach volume**, mount path `/app/.sessions`.
5. In **Variables**, add the following. Generate each secret with `openssl rand -hex 24`.

```
PORT=3000
WAHA_API_KEY=<secret 1>
WAHA_DASHBOARD_USERNAME=admin
WAHA_DASHBOARD_PASSWORD=<secret 2>
WHATSAPP_SWAGGER_USERNAME=admin
WHATSAPP_SWAGGER_PASSWORD=<secret 2>
WHATSAPP_DEFAULT_ENGINE=NOWEB
WHATSAPP_RESTART_ALL_SESSIONS=True
```

6. **Settings** > **Networking** > **Generate Domain**, port `3000`. Deploy.
7. Check the deploy log before going on:
   - `WhatsApp HTTP API is running on: ...:3000`. If it shows `:8080`, `PORT` was not applied.
     Set `PORT=3000` and redeploy.
   - No `xvfb-run` lines. Those mean the browser engine (WEBJS) is running, not NOWEB.

Every domain on this service, custom ones included, must target the port in that log line.

## 3. Connect WhatsApp
1. Open `https://<waha-domain>/dashboard` and sign in.
2. Connect to the server using your API key.
3. Start the `default` session and scan the QR code
   (phone: WhatsApp > Linked devices > Link a device).
4. Wait for status `WORKING`.

## 4. Get the channel ID
The linked number must own or administer the channel.

```bash
curl -H "X-Api-Key: <secret 1>" https://<waha-domain>/api/default/channels
```

Copy the `id` ending in `@newsletter`.

## 5. Create the bot service
1. **Create** > **GitHub Repo** > your repo. Name it `jobbot`.
2. Attach a volume, mount path `/data`.
3. In **Variables**:

```
MY_WAHA_BASE_URL=http://waha.railway.internal:3000
WAHA_API_KEY=${{waha.WAHA_API_KEY}}
WAHA_SESSION=default
MY_CHANNEL_ID=<id>@newsletter
MY_MAX_POSTS_PER_RUN=5
SEND_IMAGES=true
STATE_DB=/data/posted_jobs.db
BOT_USER_AGENT=UgandaJobsBot/2.0 (+your-contact)
RELIEFWEB_APPNAME=
```

4. **Settings** > **Deploy** > **Restart Policy**: `Never`.
5. Do not generate a domain for this service.

## 6. First run: avoid reposting old jobs
The new volume has no history.

1. **Settings** > **Deploy** > **Custom Start Command**: `python job_poster.py --mark-seen`
2. Deploy and wait for `Marked N current job(s) as seen` in the logs.
3. Change the command to `python job_poster.py --limit 1`, deploy, and check the channel.
   If nothing new has appeared since step 2, it posts 0; that is normal.
4. Clear the custom start command.

## 7. Schedule it
**Settings** > **Cron Schedule**:

```
0 3-17/2 * * *
```

Cron is UTC, so this is every 2 hours from 06:00 to 20:00 Kampala time. Deploy.
The process must exit after each run (it does); a run still active makes Railway skip the next.

## 8. Verify
After the next run, check the `jobbot` logs for the source table and `Done. Posted N job(s).`

## Status page (replaces the cron schedule)
A volume attaches to one service, so the `jobbot` service serves the page and runs the bot itself.

1. `jobbot` > **Settings**: **remove the Cron Schedule**.
2. Leave **Custom Start Command** empty. Setting `STATUS_PASSWORD` starts the status page.
3. **Restart Policy**: `On Failure`.
4. Add variables:
   ```
   PORT=8080
   STATUS_PASSWORD=<at least 12 characters>
   RUN_EVERY_MINUTES=120
   RUN_HOURS=6-20
   ```
5. **Networking** > **Custom Domain**: `status.yotweek.com` (or `yotweek.com` if nothing else
   uses it), target port `8080`. Add the DNS records Railway shows.
6. Open the domain. Any username works; the password is `STATUS_PASSWORD`.

**Run now** from a shell in the service: `python job_poster.py`.

The page cannot report its own outage. Point an uptime monitor at `/health` for that.

## Troubleshooting
| Symptom | Fix |
|---|---|
| `WAHA unreachable` | Service is named `waha`, `PORT=3000`, both in the same environment. If it persists, set `MY_WAHA_BASE_URL` to the public `https://` domain |
| `rejected the API key` | Check `WAHA_API_KEY` resolves in `jobbot` variables |
| Every request returns 502 | Domain target port differs from the port in the WAHA log |
| Session `FAILED` | The bot restarts it once. If it stays failed: **Logout**, **Start**, rescan |
| `Session has been logged out` | Check WhatsApp > Linked devices on the phone, then rescan |
| QR code needed after each redeploy | Volume is not mounted at `/app/.sessions` |
| Volume permission error | Set `RAILWAY_RUN_UID=0` on that service |
| Image posts never appear | `SEND_IMAGES=false` |
| A source shows blocked or 403 | The site may refuse datacenter traffic. Disable it in `sources.json` or ask the site for a feed |

## Updating
`git push` redeploys `jobbot`. To update WAHA, redeploy the `waha` service; for stability,
pin a version tag instead of the moving one.

## On/off switches
Add both to the `jobbot` variables. Nothing is posted until a switch is `on`.

| Variable | Controls |
|---|---|
| `PIITRADE_JOB_POSTING` | Job posts (`job_poster.py`) |
| `PIITRADE_STATUS` | Piitrade listing posts (`piitrade_status.py`) |

Use `on` or `off`. Changing a variable on Railway applies after the redeploy. When running
locally, edits to `.env` apply within 30 seconds. `--dry-run` works even when paused.

## Piitrade listings on the channel
Posts new listings from the Piitrade homepage, with photo, to `MY_CHANNEL_ID`.

1. Preview from a shell in `jobbot`: `python piitrade_status.py --dry-run`
2. Set `PIITRADE_STATUS=on`.
3. Send one: `python piitrade_status.py --limit 1`, then check the channel.

Defaults: one listing with each job run (`PIITRADE_MAX_PER_RUN=1`), at most `PIITRADE_MAX_PER_DAY=8`. Each listing is posted once.
If photos never appear, `SEND_IMAGES=false` sends the text and link only.
Without the status page, the cron run posts jobs and then the listing.
