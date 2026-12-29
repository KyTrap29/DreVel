# Google Calendar OAuth Setup Guide (BYOK)

**DreVel (Dream traVel)** uses a **Bring Your Own Keys (BYOK)** model: every user creates their own personal Google Cloud OAuth Desktop client and stores credentials strictly locally in their OS user profile:

- **Linux / macOS:** `~/.config/drevel/` (permissions `0700` / `0600`)
- **Windows:** `%APPDATA%\DreVel\`

No external server ever sees your calendar events or OAuth tokens.

> **Privacy Boundary:** Event titles, descriptions, and locations stay strictly inside Agent 3 (`CalendarGuardianAgent`). Only PII-free free/busy booleans, conflict counts, and dates are passed to other agents or the UI.

## 1. Install DreVel with Google Calendar support

Using the one-click launchers (`start_drevel.sh` / `start_drevel.command` / `start_drevel.bat`) installs `[gcal]` automatically. For manual installation:

```bash
pip install -e ".[web,gcal]"
```

## 2. Create a Google Cloud Project & enable Calendar API

1. Open [Google Cloud Console](https://console.cloud.google.com/).
2. Create a new project (e.g., `drevel-local`) or select an existing one.
3. Go to **APIs & Services → Library**, search for **Google Calendar API**, and click **Enable**.

## 3. Configure the OAuth Consent Screen

1. Go to **Google Auth Platform → Branding / Audience** (or **APIs & Services → OAuth consent screen**).
2. Choose **External** user type and fill in the required app name (`DreVel Local`) and contact email.
3. Under **Data Access / Scopes**, add:
   - `https://www.googleapis.com/auth/calendar.events` (read & write events for conflict detection and user-approved trip scheduling)
   - `https://www.googleapis.com/auth/calendar.readonly` (calendar metadata & free/busy reading)
4. Under **Audience → Test users**, add your own Google email address.

### Important: Testing mode vs. Personal "In Production" mode

- **Testing mode (default):** Works immediately for listed Test users, but Google automatically expires OAuth refresh tokens after **7 days** (you will need to re-authenticate weekly).
- **Personal "In Production" mode (unverified):** If you only use the OAuth client for your own personal account (under 100 users), you may click **Publish App** without submitting for Google OAuth Verification. Refresh tokens will no longer expire after 7 days; during login you will see Google's "Google hasn't verified this app" screen — click **Advanced → Go to DreVel Local (unsafe)** to approve your own client.

## 4. Create an OAuth Desktop Client

1. Go to **APIs & Services → Credentials → Create Credentials → OAuth client ID**.
2. Application type: **Desktop app**.
3. Download the JSON file (`client_secret_....json`).

## 5. Connect it to DreVel

Choose any of these three ways:

- **Web UI Settings (easiest):** Open `http://127.0.0.1:8765`, switch to **Settings → Calendar**, paste the JSON contents, click **Save credentials JSON**, and then **Connect Google Calendar (OAuth)**.
- **Setup Wizard:** Run `drevel setup` and paste the path to your downloaded JSON file.
- **Manual:** Save the file to `~/.config/drevel/google_credentials.json` (Linux/macOS, `chmod 600`) or `%APPDATA%\DreVel\google_credentials.json` (Windows).

## Security & Compliance Notes

- **Never commit** `google_credentials.json` or `google_token.json` to git.
- DreVel operates locally under the Google API Services User Data Policy (Limited Use): calendar data is only read/written locally on your device upon your explicit confirmation and is never sent to AI models or third-party servers.
- If you do not want to connect Google Calendar, set `backend = "ics"` in Settings to use a purely local `.ics` calendar file.
