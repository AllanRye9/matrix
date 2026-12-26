# Uganda job bot

```bash
pip install -r requirements.txt
cp .env.example .env            # or keep your existing .env
python job_poster.py --dry-run  # preview: posts nothing, records nothing
python job_poster.py
```

Keep your existing `posted_jobs.db` next to `job_poster.py`; it is upgraded in place.

## Sources
Edit `sources.json`. A source needs `name`, `pages` and `link_pattern` (a regex on the job
link's path). `feeds` (RSS/Atom) are tried first. `"enabled": false` turns one off.
Test one with `python job_poster.py --dry-run --source jobweb`.

The end-of-run table shows FOUND / NEW / STATUS per source. `empty: no links matched`
means the site changed: update its `link_pattern`.

Sites that answer 401/403 or disallow the bot in robots.txt are skipped.

## Schedule (every 2 hours)
```
0 */2 * * * cd /path/to/uganda-job-bot && /usr/bin/python3 job_poster.py >> bot.log 2>&1
```

## Troubleshooting WAHA
- HTTP 404 on the session: leave `WAHA_SESSION` empty to auto-pick the only WORKING session,
  or set it to one of the names the error lists.
- `Session ... is not WORKING`: restart the session or rescan the QR code.
- `sendImage HTTP 422`: the response body is now logged. WAHA before 2026.6.1 Core could not
  send media; update the image. The bot falls back to text either way.
- Images accepted but missing from the channel: set `SEND_IMAGES=false`.

## Status page
`python status_server.py` serves it and runs the bot on a schedule. Needs `STATUS_PASSWORD`.

## Deployment
See `DEPLOY_RAILWAY.md`.

## Tests
```bash
python -m unittest discover -s tests -t .
```

## Switches and Piitrade listings
`PIITRADE_JOB_POSTING=on` enables job posts and `PIITRADE_STATUS=on` enables listing posts to the
channel. Unset or `off` pauses them. `python piitrade_status.py --dry-run` previews listings.
