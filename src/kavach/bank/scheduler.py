"""Housekeeping that runs on incoming requests instead of a background timer.

A Cloud Run instance that scales to zero (or only gets CPU during requests) cannot be trusted to
run timers. The customer app and the staff console both poll every few seconds, so piggybacking on
those requests keeps retries and deletions on time whenever anyone is using the demo.
"""

import logging
import time

from fastapi import Request

from kavach.bank import protect, store
from kavach.bank.device_api import ring_customer
from kavach.bank.store import now

log = logging.getLogger("kavach.scheduler")
MIN_GAP_SECONDS = 10


def retry_interval(settings) -> int:
    return settings.demo_call_retry_seconds if settings.demo_mode else settings.call_retry_seconds


def maybe_tick(request: Request) -> None:
    state = request.app.state
    if time.monotonic() - getattr(state, "last_tick", 0.0) < MIN_GAP_SECONDS:
        return
    state.last_tick = time.monotonic()
    tick(request)


def tick(request: Request) -> dict:
    settings = request.app.state.settings
    with store.connect(settings.db_path) as conn:
        purged = protect.purge_participants(conn)
        to_ring, to_mark = protect.calls_due(
            conn, at=now(), interval_s=retry_interval(settings), retries=settings.call_retries
        )
        for case_id in to_mark:
            protect.mark_no_answer(conn, case_id, attempts=1 + settings.call_retries)
    for customer_id, transfer_id in to_ring:
        try:
            ring_customer(request, customer_id, transfer_id)
        except Exception as exc:  # one failed retry must not stop the others
            log.warning("Retry call failed: %s", type(exc).__name__)
    return {"purged": purged, "retried": len(to_ring), "no_answer": len(to_mark)}
