# Sending (optional, off by default)

LeadProof drafts. Sending exists for people who want it, and it stays off until **you** turn it on, set up an email account and approve each batch. Nothing ever sends on its own.

## Set up

1. Use a **separate sending domain and mailbox**, not your main one (see Risks).
2. In `leadproof.config.yaml`:
   ```yaml
   sending:
     enabled: true
     preset: gmail            # gmail | outlook | custom
     daily_cap: 25
     window: {timezone: Europe/Berlin, days: [mon, tue, wed, thu, fri], start: "09:00", end: "17:00"}
   ```
3. In `.env` (never in the config, never in git, never in chat):
   ```
   SMTP_USER=you@your-sending-domain.example
   SMTP_PASSWORD=<an app password>
   # SMTP_HOST / SMTP_PORT / SMTP_SECURITY only for preset "custom"
   ```
   - **Gmail:** turn on 2-step verification, then create an **app password**. Your normal password will be refused. Google Workspace admins can disable app passwords.
   - **Outlook / Microsoft 365:** same idea with an app password (2-step verification on). Microsoft has been restricting password-based SMTP for many accounts and I have not verified the current state; if login fails, use `preset: custom` with a provider that offers SMTP credentials (for example a transactional mail service) or check Microsoft's current SMTP AUTH rules.
4. `leadproof send test` checks login and sends nothing. `leadproof doctor` lists what is missing.

## Flow

```
leadproof draft generate          # drafts, as always
leadproof send plan               # builds a batch from ready drafts that pass the gate; prints a hash
leadproof send show 1             # READ EVERY MESSAGE
leadproof send approve 1 --hash <hash>
leadproof send run 1 --dry-run    # preview: what would go, nothing sent
leadproof send run 1
```

- **Approval is bound to the exact text.** The hash covers every recipient, subject and body. Edit any draft after approving and `run` refuses until you re-approve.
- **Checked again just before each message:** the compliance gate, the opt-out ledger (your stop list lives there), your opt-out line and postal address in the body (required for sending whatever rule packs say), and that the lead has not been contacted.
- **Pacing:** a send window, a daily cap (default 25) with a warm-up ramp (starts at 5 and adds 2 a day, up to the cap), and a random wait of 45 to 180 seconds between messages.
- **Kill switch:** `leadproof send stop`. It also trips by itself after 3 failures in a row, or when 2 or more of your last 20 messages bounced and that is 10% or more. `leadproof send resume` clears it after you fix the cause.
- **Bounces:** LeadProof does not read your inbox. When you see a bounce or a "stop" reply, run `leadproof send bounce --email them@example.com`. That adds the address to the permanent opt-out ledger and counts toward the kill switch.
- **Log:** every attempt (sent, failed, refused, bounce) goes to the `sent_log` table in your local database. The password is never stored or printed; error messages are scrubbed.
- Sent leads become `contacted`, and a lead is never sent a second cold message.

Approval is by CLI. A panel approval screen is not built.

## Risks, plainly

**Deliverability.** Cold email from a new or personal address is easily marked as spam. Reputation damage sticks to the domain. Use a **separate domain** (a look-alike of your brand, such as a `.co` or a "get" prefix, with a real website and honest identity), set up SPF, DKIM and DMARC for it, warm it up slowly, and keep volume low. Your main mailbox should never be the sender: if the domain is blocked, your normal email must survive. Free Gmail and Outlook accounts have sending limits and acceptable-use rules that cold outreach can breach; read them, because the account can be suspended. The built-in cap and warm-up help; they do not make a bad list safe.

**The law.** The rule packs are engineering summaries, not legal advice. In short:
- **US (CAN-SPAM):** no deceptive headers or subjects, a postal address, a working opt-out honoured promptly.
- **EU / UK:** GDPR plus e-privacy rules. Cold B2B email to a named person at a company is restricted or needs a legitimate-interest case, and some countries (Germany, for example) are strict about unsolicited email even to businesses. This is the highest-risk region.
- **Canada (CASL):** consent rules are strict; business-contact exemptions are narrow.
- **India (DPDP):** I have not verified how the Act and its rules apply to B2B contact data. Take advice.
The gate can enforce your opt-out and address rules. It cannot decide whether you may email a given person. You are the sender and the responsible party.

**Also:** send only from accounts you own. Never from an employer's mailbox or network. Replies and complaints are your job: answer them, and add an opt-out for anyone who asks. If a message needs a lawyer, ask one before sending.
