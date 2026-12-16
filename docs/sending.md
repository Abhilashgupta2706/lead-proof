# Sending (optional, off by default)

LeadProof drafts. Sending exists for people who want it, and it stays off until **you** turn it on and set up an email account. Two modes: `sending.mode: manual` (default) where you approve each batch and click Send, and opt-in `sending.mode: auto` (see "Automatic mode" below) which only runs while you have armed it in the panel. Nothing sends unless you set it up that way; skills and assistants cannot send or arm.

## Set up

1. Use a **separate sending domain and mailbox**, not your main one (see Risks).
2. In `leadproof.config.yaml`:
   ```yaml
   sending:
     mode: manual             # manual (default) | auto, see "Automatic mode"
     enabled: true
     preset: gmail            # gmail | outlook | custom
     daily_cap: 25
     timezone: Europe/Berlin  # which clock "a day" follows for the daily cap
     # window: {days: [mon, tue, wed, thu, fri], start: "09:00", end: "17:00"}   # optional; absent = any time
   ```
3. In `.env` (never in the config, never in git, never in chat):
   ```
   SMTP_USER=you@your-sending-domain.example
   SMTP_PASSWORD=<an app password>
   # SMTP_HOST / SMTP_PORT / SMTP_SECURITY only for preset "custom"
   ```
   - **Gmail:** turn on 2-step verification, then create an **app password**. Your normal password will be refused. Google Workspace admins can disable app passwords.
   - **Outlook / Microsoft 365:** same idea with an app password (2-step verification on). Microsoft has been restricting password-based SMTP for many accounts and I have not verified the current state; if login fails, use `preset: custom` with a provider that offers SMTP credentials (for example a transactional mail service) or check Microsoft's current SMTP AUTH rules.
4. `leadproof send test` checks the login and sends nothing. `leadproof doctor` lists what is missing.

## Flow

```
leadproof draft generate          # drafts, as always
leadproof send plan               # prepares a batch from ready drafts that pass the gate
leadproof send show 1             # prints it; READ EVERY MESSAGE
leadproof ui                      # open the panel, Send tab
```

In the panel: **Review** the batch, **Approve this exact batch**, optionally **Preview** (sends nothing), then type `SEND <count>` and click **Send now**.

**Only a person clicking in the panel can send. This is a hard rule.** There is no command-line `send run` or `approve`, no skill and no agent route that sends. An assistant, even one you ask nicely, will refuse to send for you. The rule is enforced three ways:
- code: `send.run` refuses to start without a one-time ticket that only the panel's send handler creates (bound to one batch and its approved hash, valid two minutes, usable once), and `tests/test_send_ui_only.py` scans the source so no other module can send or issue a ticket;
- panel: every send request needs this browser session's CSRF token, a batch you approved, a fresh confirmation step, and the typed phrase; it is refused on the `--lan` panel unless you set `sending.allow_lan`;
- instructions: every skill and `AGENTS.md` say never send.

Honest limit: a program running as you on your own computer that can read the panel's session URL could imitate a click. No code can tell a human from a script on the same machine. The friction and the rules are there to stop mistakes and well-behaved agents, not malware you run yourself.

- **Approval is bound to the exact text.** The hash covers every recipient, subject and body. Edit any draft after approving and sending is refused until you approve again.
- **Checked again just before each message:** the compliance gate, the opt-out ledger (your stop list lives there), your opt-out line and postal address in the body (required whatever rule packs say), and that the lead has not been contacted.
- **Pacing:** an optional send window (none by default, so you choose your own hours; worth setting if you use auto mode), a daily cap (default 25) with a warm-up ramp (starts at 5, adds 2 a day, up to the cap), and a random wait of 45 to 180 seconds between messages.
- **Kill switch:** `leadproof send stop` or the panel's Stop. It also trips by itself after 3 failures in a row, or when 2 or more of your last 20 messages bounced and that is 10% or more. `send resume` clears it after you fix the cause.
- **Bounces:** By default LeadProof does not read your inbox (an optional read-only check exists: [Inbox](inbox.md)). When you see a bounce or a "stop" reply, run `leadproof send bounce --email them@example.com`. That adds the address to the permanent opt-out ledger and counts toward the kill switch.
- **Log:** every attempt (sent, failed, refused, bounce) goes to the `sent_log` table in your local database. The password is never stored or printed.
- Sent leads become `contacted`, and a lead is never sent a second cold message.

## Automatic mode (opt-in, off by default)

Default is `sending.mode: manual`: you read a batch and click Send. If you want unattended sending, set `sending.mode: auto` and `sending.enabled: true` in your own config, then:

1. Approve the leads you are happy to contact (panel, Leads tab). Auto mode sends only to leads with status `approved`.
2. Open the panel, Send tab, and **arm** automatic sending for 1 to `sending.auto_max_days` days (default 7, max 14) by typing `ARM <n> DAYS`. Arming cannot be done from the command line, a skill or an agent.
3. Run `leadproof send auto` from your scheduler (cron, Task Scheduler). Each pass builds a batch of at most `sending.auto_max_per_run` (default 10) approved, gate-passing leads, and sends inside the send window if you set one, under the daily cap with warm-up, with random gaps.

Before every message the gate and the opt-out ledger are re-checked. The kill switch, bounce trip and repeated-failure trip stop it. `leadproof send disarm` or the panel's Disarm button removes permission at once.

What auto mode does NOT do: it does not read the drafts for you. You approve leads, not text, so check your draft template and opt-out line first. It is not tested against real mail servers (tests use a loopback fake). Anyone who can write to your database or `.env` on your machine can arm or change it; keep the machine yours.

## Risks, plainly

**Deliverability.** Cold email from a new or personal address is easily marked as spam. Reputation damage sticks to the domain. Use a **separate domain** (a look-alike of your brand, such as a `.co` or a "get" prefix, with a real website and honest identity), set up SPF, DKIM and DMARC for it, warm it up slowly, and keep volume low. Your main mailbox should never be the sender: if the domain is blocked, your normal email must survive. Free Gmail and Outlook accounts have sending limits and acceptable-use rules that cold outreach can breach; read them, because the account can be suspended. The built-in cap and warm-up help; they do not make a bad list safe.

**The law.** The rule packs are engineering summaries, not legal advice. In short:
- **US (CAN-SPAM):** no deceptive headers or subjects, a postal address, a working opt-out honoured promptly.
- **EU / UK:** GDPR plus e-privacy rules. Cold B2B email to a named person at a company is restricted or needs a legitimate-interest case, and some countries (Germany, for example) are strict about unsolicited email even to businesses. This is the highest-risk region.
- **Canada (CASL):** consent rules are strict; business-contact exemptions are narrow.
- **India (DPDP):** I have not verified how the Act and its rules apply to B2B contact data. Take advice.
The gate can enforce your opt-out and address rules. It cannot decide whether you may email a given person. You are the sender and the responsible party.

**Also:** send only from accounts you own. Never from an employer's mailbox or network. Replies and complaints are your job: answer them, and add an opt-out for anyone who asks. If a message needs a lawyer, ask one before sending.

A draft with an unfilled `[[ ]]` slot (a Use anyway draft before you write your opening line) is never planned, approved or sent: the gate and the send-time check both refuse it.

## After a reset: nobody is emailed twice (2.0.0)
Every address the engine sends to is also saved in the already-contacted ledger as a keyed hash. No reset level clears it, and a hard reset copies the sent log into it before the log is deleted. The compliance gate refuses a lead whose address is in the ledger (`already_contacted`), so a person you find again after a hard reset is still not emailed a second time. This covers mail sent by this engine only. Mail you sent by hand or with another tool is not in it; reading your Sent folder for that is not built. The ledger is personal data in coded form, not anonymous: the key is in the same database. `leadproof erase` removes a person's entry on a verified erasure request; only opt-outs outlive an erase.
