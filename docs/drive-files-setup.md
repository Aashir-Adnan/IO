# Google Drive files: one-time setup

IO can fetch files from your Google Drive and upload files to it ("get lease.pdf from my Drive",
"upload ~/Documents/invoices to my Drive", "what's in my Drive folder Finance"). It uses **your own**
Google OAuth client, the same way memory sync and Gmail do, so there is no IO-owned Google app and no
Google verification process. It's free and takes about five minutes. If you already did this for
memory sync, **reuse the same project and client**: you only add the Drive scopes below.

## Steps

1. **Project.** [console.cloud.google.com](https://console.cloud.google.com) → create a project (any name, e.g. "IO").
2. **Enable the API.** APIs & Services → Library → **Google Drive API** → Enable.
3. **Consent screen.** Google Auth Platform (or "OAuth consent screen") → user type **External**, app name "IO",
   your email. Under *Data access / Scopes* add:
   - `.../auth/drive.readonly` (see and download your existing files)
   - `.../auth/drive.file` (create and change only the files IO itself creates)

   Then **Audience → Publish app → "In production"**. This matters: while the app is left in *Testing*, Google
   expires its refresh tokens after **7 days** and IO will ask you to reconnect every week. (If you'd rather
   stay in Testing, add your own Google account under *Test users* and press **Connect Drive files** again each week.)
4. **Client.** Credentials → Create credentials → **OAuth client ID** → Application type **Desktop app**.
   No redirect URI to enter: IO uses Google's loopback flow on `http://localhost`. Copy the client ID and secret
   (an installed-app secret isn't confidential).
5. **Paste them** in `config.local.toml` (gitignored, never `config.toml`). Skip if memory sync/Gmail already have them:
   ```toml
   [sync]
   client_id = "…apps.googleusercontent.com"
   client_secret = "…"
   ```
   (`[sync] enabled` stays as it is; the sync switch and Drive files are independent.)
6. **Restart IO**, then Settings → Account & sync → **Connect Drive files**. Your browser opens Google's consent screen.
   Because it's your own unverified app you'll see *"Google hasn't verified this app"*: **Advanced → Go to IO (unsafe)**,
   and tick **both** Drive boxes. IO stores only a refresh token, in your OS keychain, under its own entry.

Disconnect any time in the same place (clears the token). To revoke on Google's side too:
[myaccount.google.com/permissions](https://myaccount.google.com/permissions).

## What IO can and can't do

| | |
|---|---|
| Find, list, download any of your Drive files | yes (`drive.readonly`) |
| Export Google Docs / Sheets / Slides | yes: Docs → `.docx`, Sheets → `.xlsx`, Slides → `.pdf` (Google's limit: 10 MB per export) |
| Upload | yes, always after you press **Allow**, always into a Drive folder named **IO uploads** (a subfolder if you say "in Taxes") |
| Change, replace or delete existing Drive files | never. An upload whose name is taken gets a new name (`report (2).pdf`) |
| Upload into a folder you made yourself | no: `drive.file` only lets IO write in folders it created. This is why uploads go to *IO uploads* |

Downloads land in `~/Downloads/IO` (or the folder you name, or `[drive] download_dir`) and never overwrite
a local file. Limits: `[drive] max_download_mb` / `max_upload_mb` (default 2048 each).

## Why these scopes

* `drive.file` alone is the narrowest, and non-sensitive (no Google review for anyone), but it can't see files
  you didn't create with IO, so "get lease.pdf from my Drive" wouldn't work.
* `drive.readonly` adds browsing and fetching. It's a *restricted* scope: public apps need a security audit,
  but an app only you use, in your own project, doesn't (you're the only user; Google shows the unverified warning).
* The full `drive` scope would let IO edit and delete everything. IO doesn't need it, so it never asks.

## If it stops working

* *"IO's Drive access expired or was revoked"*: press **Reconnect Drive files**. Weekly means the consent screen is
  in *Testing* (step 3).
* *"Google didn't grant every permission"*: reconnect and leave both Drive boxes ticked.
* *"Your Google Drive is full"*: free space at [drive.google.com/drive/quota](https://drive.google.com/drive/quota).
