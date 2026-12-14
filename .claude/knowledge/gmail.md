# Gmail (read + write)

Rule: `rules/local-first.md` case 10. Boundary: `rules/llm-boundaries.md` (Mail).

## Pieces
- `widgets/mail_filter.py` `noise_reason(headers, starred)` — the Important
  widget's rules, headers only, no model: query
  `is:unread (is:starred OR (is:important category:primary))`, fetch 25, drop
  "bulk" (List-Unsubscribe / List-Id / Precedence bulk / Auto-Submitted),
  "job" (ATS + job-board domains, careers/recruiting/talent… senders,
  "your … application" / "thank you for applying" subjects) and "automated"
  (no-reply / notifications / newsletter… senders); starred always shows.
  User decision 2026-12-13: job-application updates are not important.
- `widgets/gmail.py` `GmailConnector` — sign-in state, `GMAIL_SCOPES = [gmail.modify]`,
  `status()` (`configured`, `connected`, `connecting`, `error`, `needs_reconsent`),
  `important()` for the widget (metadata only), `client()` → `GmailClient` or
  `MailUnavailable(not_set_up | not_connected | reconnect)`. Loads the token with
  the scopes it was *granted* (`auth.granted_scopes`, keychain `<account>.scopes`);
  a token saved before that record existed counts as `gmail.readonly`.
- `sync/auth.py` — `sign_in` records granted scopes (`save_granted`), sets
  `OAUTHLIB_RELAX_TOKEN_SCOPE` so an unticked box is reported, not raised.
- `mail/client.py` — `MailQuery` + `build_query` (strips quotes/colons/parens from
  user words), `GmailClient` (search=metadata, body=full → plain text capped
  6000 chars, send, create_draft, batchModify), `Draft` (frozen; `digest()`, MIME).
- `mail/intent.py` — `parse(text, today, people)` → `MailIntent` or None. Actions:
  list, summarize, about, reply, draft, send, archive, mark_read. Read questions
  need a mail word; "remind me to email…" is never mail. Windows: today,
  yesterday, this/last week, this month, last N days.
- `mail/recipients.py` — `check(to, allowed)`: valid, ≤5, in the allowed set
  (typed by the user, or a sender in their mailbox).
- `mail/turn.py` — `MailTurn.handle` / `resolve`, templates, `PendingMail`.
  `last_ids` (memory only) backs "archive that". Gmail errors → "Gmail error: …";
  insufficient-scope → reconnect text.
- `mail/agent.py` `MailQuestion` — action `ask` (question-shaped mail text:
  what/when/did/has/was…, not "any/show/check/did I get" which stay `list`).
  Seed search: sender+words → sender only → words only. Tools `search_mail`
  (sender, words, unread, days) and `read_mail(id)`; max 6 steps, 5 reads,
  4000 chars a body, repeat calls refused, forced no-tool answer at the budget.
  Prompt `mail_agent.txt` (voiced). Uses `Backend.agent_step`, like the agent.
- `mail/model.py` + prompts `mail_compose.txt` (not voiced) / `mail_summary.txt`
  (voiced) — the only two model calls; every backend implements
  `compose_mail` / `summarize_mail` (hybrid → cloud).
- Orchestrator: `self.mail` (set by the service), `_mail_precheck` runs after the
  completion precheck, before web; `PendingMail` is resolved before store replay.
  Results are `intent="mail"`, markdown.
- UI: `frontend/gmail.js` `gmailMessage()` (node-tested) → Account & sync row
  (Connect / Reconnect / Disconnect); `conversation.js` shows Allow / Don't allow
  for `intent === "mail"` before the numbered-choice check; widget shows
  "Reconnect Gmail" when `needs_reconsent`.

## Google setup (done on the dev machine 2026-12-13)
Same Cloud project + Desktop OAuth client as sync (`memory-sync.md`). Enable
**Gmail API**; consent screen Data access → add `.../auth/gmail.modify`
(restricted scope; fine unverified for your own account). In **Testing** the
refresh token expires after 7 days → widget/Settings say "Reconnect". Publishing
to production needs Branding home page + privacy policy links; not done yet.
Connect shows "Google hasn't verified this app" → Continue; tick "Read, compose,
and send emails".

## Verified live 2026-12-13
Connect, widget feed, "show my unread emails" (no model call), a draft (ungated,
nothing sent), and one send to the user's own second address after Allow.
"What was the last email update from Marjo from S3 regarding my employment"
→ the loop opened the right email and answered (~3 s, local model).

## Not yet
Labels other than archive/read; attachments; forwarding; contact addresses on
`people` (names resolve via the mailbox today); "reply to the second one".
