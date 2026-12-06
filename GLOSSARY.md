# Glossary

Use these terms exactly in code, tickets, tests and docs.

| Term | Meaning | Avoid |
|---|---|---|
| **Customer** | The bank's account holder making a transfer. Often the victim. | user, victim (in code) |
| **Scammer** | The fraudster posing as police, CBI, ED or customs. Never talks to Kavach directly. | caller |
| **Transfer** | Any money movement the customer starts: FD premature closure, NEFT/RTGS to a payee, or a UPI payment. | transaction (ambiguous), payment (UPI only) |
| **Entry point** | Where a transfer starts: `app` (bank app / net banking), `branch` (teller counter) or `upi` (any UPI app). | mode, channel |
| **Risk rule** | A deterministic rule in the mock core banking system that flags a transfer for a Kavach check. Not AI. | trigger rule |
| **Cooling-off** | State of a flagged app or branch transfer: the money waits until the Kavach check finishes. | pause (UI copy only) |
| **Decline and verify** | The UPI equivalent of cooling-off: the bank declines the risky UPI payment, then Kavach calls. A cleared check ends it as `declined_verified`: the declined payment never executes, and the customer pays again. | |
| **Kavach check** | One consented check with the customer about one transfer, by voice, by tapping, or from the pause screen. Ends as `cleared`, `clear_pending_ack`, `escalated`, `declined_consent` or `no_answer`. | call, session (session is the ADK term) |
| **Tap check** | The Kavach check without talking: consent and three questions answered by tapping full sentences in the customer's language. | form |
| **Safe closing** | Kavach's scripted end of a high-risk call: a safety fact framed as advice to every customer, the truth about the money, an offer to end the other call and an officer callback. Never says scam or fraud. | |
| **Risk assessment** | The Risk Specialist's structured output: score, level, signals, cited advisories, staff prompt. | |
| **Signal** | One piece of evidence: a scam-script phrase, an isolation cue, an emotion cue, or transaction context. | |
| **Signal type** | One of nine scam behaviours a signal can name (e.g. `authority_impersonation`, `isolation_secrecy`, `money_for_verification`). Five are critical, four are warnings. | |
| **Risk level** | `low`, `medium` or `high`, decided by code from the score and signal types, never by the model. Only a verified `low` lets the voice agent clear a check. | risk band |
| **Citation guard** | Code that rejects an assessment unless every cited advisory exists, covers the signal's type, and the evidence is the customer's own words. A rejected answer is retried once, then escalated. | |
| **Advisory** | A public RBI, I4C or police guidance item in the advisory corpus. Every flag must cite one. | |
| **Case** | What staff work on for a flagged transfer. States: `open` → `hold_confirmed` → `released` or `protected`. | ticket, alert |
| **Staff** | A signed-in teller, branch manager or fraud-ops officer. The only people who can act on money. | operator, admin |
| **Role** | What a principal may do. Staff roles: `teller`, `branch_manager`, `fraud_ops`. Agent roles (`voice_agent`, `back_office_agent`) are fixed by code and can never hold or release. | permission level |
| **Hold** | A soft hold on a transfer, placed only by staff. Release needs a manager or fraud-ops officer and a reason. | block, freeze |
| **Confirmation token** | Short-lived signed token minted by a staff action, bound to one staff member, case and action, single use. The hold executor refuses to run without one. | |
| **Hold executor** | `place_hold` / `release_hold` in `kavach.bank.holds`: the only code that changes a hold. | |
| **Audit log** | Append-only record of every system and staff action, naming who did it. A case's action log is its slice of the audit log. | history |
| **Registered device** | A customer's phone that proved itself with a one-time SMS code (simulated device binding). Only registered devices receive the bank call. | trusted device |
| **Counter check** | A Kavach check at the branch, through the teller's tablet (channel `branch`). Same check as the phone; only the teller sees the transcript, risk level and private prompt. | tablet check |
| **Bank call** | The bank reaching a customer about a paused transfer: a push notification (or in-app banner) that opens the incoming-call screen. States: `ringing`, `answered`, `declined`, `missed` (replaced by a newer call). | callback (UI copy only) |
| **Trusted contact** | A family member the customer nominated in advance. Receives the WhatsApp alert. | emergency contact |
| **Protect pack** | What runs after a confirmed hold: trusted-contact alert, 1930 complaint packet, risk-register entry. | |
| **Participant** | A real person who joined the demo as themselves (with consent). Never listed publicly; numbers masked; deleted after 24 hours. | user |
| **No answer** | A case whose bank call went unanswered after all retries. Gets priority and recommends alerting the trusted contact. | |
| **1930 packet** | A pre-filled complaint for the national cybercrime helpline / portal. Kavach never submits it. | |
| **Verified payee** | A payee (or UPI ID) a cleared check, or a staff release, approved for this customer, so a retry goes through. Stored per customer in `upi_ids` as `verified`. | whitelisted |
| **UPI ID under review** | A UPI ID whose payment the rules declined (`review`), or that staff blocked after a hold (`blocked`). Further payments to it are declined at once (`declined_under_review`) until a verified-low check or a staff release. Set by the rules or staff, never by the AI. | blacklisted |
| **Voice agent** | The ADK live agent that talks to the customer during a Kavach check. | bot |
| **Risk Specialist** | The separate ADK agent, served over A2A, that produces risk assessments. | risk model |
| **Back-office agent** | The read-only ADK agent on Agent Runtime that answers fraud-team questions in Ask Kavach and writes the morning digest's summary. | orchestrator (deck term) |
| **Morning digest** | Yesterday's numbers, counted by code, with a few sentences by the back-office agent. Cloud Scheduler makes one at 9:00 India time; staff can make one on the Insights page. | daily report |
| **Synthetic history** | The two years of invented closed cases (`history_cases`) behind the Insights charts. Never read by the case queue, the rules or the agent. | historical data, past cases |
