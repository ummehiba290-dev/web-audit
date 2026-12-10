# Ummehiba Web Audit

Professional website diagnostics and a human-reviewed engineering lead workflow.

## Current operating mode

- Automated cold outreach is disabled until a per-recipient approval workflow records source evidence, country, subscriber type, lawful basis, reviewer and opt-out status.
- Unpublished or guessed email addresses are never generated. A missing public contact address is treated as no contact.
- Automatic replies are disabled by default. Inbound messages require human review before commercial commitments.
- No guaranteed Core Web Vitals score, delivery time, traffic uplift or payment outcome is promised.
- TLS certificate verification stays enabled. MX records do not prove mailbox existence or lawful outreach.

## GitHub Actions

The audit workflow runs on its configured schedule and can also be started manually. Optional secrets: GMAIL_USER, GMAIL_APP_PASSWORD, GEMINI_API_KEY, DISCORD_BOSS_WEBHOOK and DEAL_LOCK_WEBHOOK. Never commit credentials, mailbox data, private customer information or webhook URLs.

## Local development

Install dependencies from requirements.txt, then run `python -m unittest discover -s tests -v` and `python audit_hunter.py`.
