# Renew the YouTube refresh token

## Symptom

A workflow run fails with:

`YouTube refresh token expired - re-run tools/get_refresh_token.py`

That is a hard failure (`invalid_grant`, exit 1). Uploads cannot continue until `YT_REFRESH_TOKEN` is replaced.

## Cause

The OAuth app in Google Cloud project **naveen-daily-shorts** is in **Testing** mode. Refresh tokens for Testing apps expire after **7 days**.

To stop the 7-day expiry, open [Google Cloud Console](https://console.cloud.google.com/) → project **naveen-daily-shorts** → **APIs & Services** → **OAuth consent screen** → **Publish app** (Production). After that, the refresh token lasts until it is revoked or unused for **6 months**. The “unverified app” warning on the consent screen stays; that is expected.

Do not put client secrets, refresh tokens, or anything under `.secrets/` in this repo, in issues, or in chat.

## Renewal steps

1. On a machine that can open a browser to `http://localhost:8765/` (the box is fine), with the Desktop client JSON that is **not** in git:

   ```bash
   python tools/get_refresh_token.py /path/to/client_secret.json
   ```

   The helper should serve the OAuth redirect on **port 8765** (`run_local_server(port=8765, open_browser=False)` if you are on the box and will open the consent URL yourself). The stock script uses a random port unless you change that.

2. Sign in as **the channel's Google account** (the Naveen Daily channel owner).
3. Approve the Google phone / 2FA prompt.
4. If Google shows “This app isn’t verified”, click **Advanced** → **Go to naveen-daily-shorts (unsafe)**.
5. Tick **all** requested scopes, then **Continue**.
6. Put the new refresh token in the GitHub Actions secret (values go in via stdin or the prompt; never paste them into the repo or this page):

   ```bash
   gh secret set YT_REFRESH_TOKEN --repo coolnaveen99/naveen-daily-shorts
   ```

   Also update `YT_CLIENT_ID` and `YT_CLIENT_SECRET` the same way if the Desktop OAuth client itself changed. The refresh token only works with the client that minted it.

7. Verify the token against the YouTube API. This should print the Naveen Daily channel id and title only — not the token:

   ```bash
   python - <<'PY'
   import os
   from google.auth.transport.requests import Request
   from google.oauth2.credentials import Credentials
   from googleapiclient.discovery import build

   creds = Credentials(
       token=None,
       refresh_token=os.environ["YT_REFRESH_TOKEN"],
       token_uri="https://oauth2.googleapis.com/token",
       client_id=os.environ["YT_CLIENT_ID"],
       client_secret=os.environ["YT_CLIENT_SECRET"],
       scopes=["https://www.googleapis.com/auth/youtube"],
   )
   creds.refresh(Request())
   item = build("youtube", "v3", credentials=creds, cache_discovery=False).channels().list(
       part="snippet", mine=True
   ).execute()["items"][0]
   print(item["id"], item["snippet"]["title"], item["snippet"].get("customUrl"))
   PY
   ```

   Expect `UCi6N4zCZHPny7yLd3TnGTag`, **Naveen Daily**, `@naveendailyofficial`.

8. Re-dispatch the workflow, for example:

   ```bash
   gh workflow run shorts.yml --repo coolnaveen99/naveen-daily-shorts --ref main -f skip_upload=false
   ```

   Or use **Actions → Naveen Daily Shorts → Run workflow**.

If the script prints no refresh token, remove the app’s access at [Google Account permissions](https://myaccount.google.com/permissions) and run step 1 again.

## Last renewed

Last renewed **27 Nov 2026, 6:52 AM IST**. If the consent screen is still in Testing, the next expiry is about **4 Dec 2026**. Publish the app to Production to avoid repeating this every week.
