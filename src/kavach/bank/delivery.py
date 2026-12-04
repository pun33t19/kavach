"""Send one message on every live channel (WhatsApp, SMS, email) and record each send."""

from fastapi import Request

from kavach import alerts
from kavach.bank import protect, store


def deliver(
    request: Request,
    *,
    kind: str,
    body: str,
    phone: str | None,
    email: str | None,
    live: bool,
    customer_id: str,
    case_id: str | None,
    sent_by: str,
    fields: dict | None = None,
) -> list[dict]:
    """Real messages go only to people who joined the demo themselves (`live`). The synthetic
    customers' numbers are made up and could belong to a stranger, so theirs go to the outbox, as
    does everything when no live channel is configured. Email goes only to an address on file.
    """
    senders = request.app.state.senders if live else []
    targets = [(s, email if s.channel == "email" else phone) for s in senders]
    targets = [(s, to) for s, to in targets if to] or [(alerts.Outbox(), phone or email or "")]
    sent = []
    for sender, to in targets:
        provider_id, status, error = sender.send(to, body, kind=kind, fields=fields)
        with store.connect(request.app.state.settings.db_path) as conn:
            alert = protect.record_alert(
                conn,
                case_id=case_id,
                customer_id=customer_id,
                kind=kind,
                to=to,
                provider=sender.name,
                provider_id=provider_id,
                status=status,
                error=error,
                body=body,
                sent_by=sent_by,
            )
        sent.append(alert)
    return sent


def sender_named(request: Request, name: str):
    return next((s for s in request.app.state.senders if s.name == name), None)
