"""Gmail read + write for chat (see .claude/knowledge/gmail.md).

Deterministic first: `intent.parse` recognises mail requests with patterns and
the people table, `client.build_query` writes the Gmail search, `turn.MailTurn`
answers with templates. The model is called only to write an email's text
(`Backend.compose_mail`) or to summarise message bodies (`Backend.summarize_mail`).
Every send / archive / mark-read waits for an Allow in the UI (`PendingMail`)."""
