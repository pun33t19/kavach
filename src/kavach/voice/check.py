"""The check controller: per-call state and every decision, in code.

The voice agent only talks. This controller:
- refuses to analyse anything before the customer consents (invariant 5);
- runs Risk Specialist assessments in the background after each customer reply, one at a time,
  always on the latest transcript (rolling, single-flight);
- on a verified high, escalates at once and tells the agent to deliver the safe closing;
- on clear_check, waits (bounded) for a fresh assessment and clears only on a verified low;
  anything else, including a timeout, escalates.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from kavach import risk_client
from kavach.bank import checks, store
from kavach.config import Settings
from kavach.risk.assessment import AssessmentRequest, RiskAssessment, Turn

log = logging.getLogger("kavach.voice")

CONTROL_PREFIX = "[KAVACH CONTROL]"
Assess = Callable[[AssessmentRequest, Settings], Awaitable[RiskAssessment]]


class CheckController:
    def __init__(
        self,
        *,
        settings: Settings,
        check_id: str,
        transfer: dict,
        language: str,
        assess: Assess | None = None,
    ):
        self.settings = settings
        self.check_id = check_id
        self.transfer = transfer
        self.language = language
        self.turns: list[Turn] = []
        self.consent: bool | None = None
        self.latest: RiskAssessment | None = None
        self.outcome: str | None = None
        self.events: asyncio.Queue[tuple[str, dict]] = asyncio.Queue()
        self._assess = assess or risk_client.assess
        self._task: asyncio.Task | None = None
        self._dirty = False
        self._assessed_customer_turns = 0  # customer turns covered by self.latest
        self._inflight_customer_turns = 0  # customer turns covered by the running assessment

    # --- helpers ------------------------------------------------------------------------------

    def _db(self, fn, *args, **kwargs):
        with store.connect(self.settings.db_path) as conn:
            return fn(conn, *args, **kwargs)

    def _emit(self, kind: str, **payload) -> None:
        self.events.put_nowait((kind, payload))

    def _customer_turns(self) -> int:
        return sum(1 for t in self.turns if t.speaker == "customer")

    def transfer_summary(self) -> dict:
        t = self.transfer
        return {k: t.get(k) for k in ("kind", "entry_point", "amount", "flag_reasons")}

    def _set_outcome(self, outcome: str) -> str:
        self.outcome = outcome
        self._emit("outcome", outcome=outcome)
        return outcome

    # --- conversation -------------------------------------------------------------------------

    def add_turn(self, speaker: str, text: str) -> None:
        text = text.strip()
        if not text:
            return
        self.turns.append(Turn(speaker=speaker, text=text[:2000]))
        if speaker == "customer" and self.consent and self.outcome is None:
            self._request_assessment()

    def add_latency(self, ms: int) -> None:
        if 0 <= ms < 120_000:
            self._db(checks.add_latency, self.check_id, ms)

    def record_consent(self, agreed: bool) -> str:
        if self.consent is not None:
            return "already_recorded" if self.outcome is None else self.outcome
        self._db(checks.record_consent, self.check_id, agreed)
        self.consent = agreed
        if not agreed:
            return self._set_outcome("declined_consent")
        # Anything the customer already said after the consent question can now be analysed.
        if self._customer_turns():
            self._request_assessment()
        return "continue"

    # --- rolling assessment -------------------------------------------------------------------

    def _running(self) -> bool:
        return self._task is not None and not self._task.done()

    def _request_assessment(self) -> None:
        if self._running():
            # Re-run only if the transcript grew past what the running assessment covers.
            if self._customer_turns() > self._inflight_customer_turns:
                self._dirty = True
            return
        self._task = asyncio.create_task(self._assessment_loop())

    async def _assessment_loop(self) -> None:
        while True:
            self._dirty = False
            customer_turns = self._customer_turns()
            self._inflight_customer_turns = customer_turns
            request = AssessmentRequest(
                language=self.language,
                transfer=self.transfer_summary(),
                transcript=self.turns[-60:],
            )
            started = asyncio.get_running_loop().time()
            log.info("check %s: assessing %s customer turns", self.check_id, customer_turns)
            result = await self._assess(request, self.settings)
            log.info(
                "check %s: assessment %s/%s in %.1fs",
                self.check_id,
                result.status,
                result.level,
                asyncio.get_running_loop().time() - started,
            )
            if self.outcome is not None:
                return
            self.latest = result
            self._assessed_customer_turns = customer_turns
            self._db(checks.save_assessment, self.check_id, result)
            self._emit(
                "assessment",
                status=result.status,
                level=result.level,
                emotion_cue=result.emotion_cue,
                signals=[s.type for s in result.signals],
            )
            if result.status == "ok" and result.level == "high":
                await self.escalate("risk_high", result)
                self._emit(
                    "control",
                    text=f"{CONTROL_PREFIX} Verified high risk. Deliver the safe closing now, "
                    "then stop asking questions.",
                )
                return
            if not self._dirty:
                return

    def adopt_assessment(self, result: RiskAssessment) -> None:
        """Use an assessment made outside the rolling loop (the tap check's single assessment)."""
        self.latest = result
        self._assessed_customer_turns = self._customer_turns()
        self._db(checks.save_assessment, self.check_id, result)

    async def _wait_for_assessments(self) -> None:
        while self._task and not self._task.done():
            await asyncio.shield(self._task)

    # --- decisions ----------------------------------------------------------------------------

    async def escalate(self, reason: str, assessment: RiskAssessment | None = None) -> str:
        if self.outcome is not None:
            return self.outcome
        self._db(checks.escalate, self.check_id, reason=reason, assessment=assessment)
        return self._set_outcome("escalated")

    async def decide(self, timeout: float | None = None) -> str:
        """Called by the agent's clear_check tool. Clears only on a fresh, verified low."""
        if self.outcome is not None:
            return self.outcome
        if not self.consent:
            return await self.escalate("no_consent")
        covered = max(
            self._assessed_customer_turns,
            self._inflight_customer_turns if self._running() else 0,
        )
        if self.latest is None and not self._running() or self._customer_turns() > covered:
            self._request_assessment()
        timeout = self.settings.check_decision_seconds if timeout is None else timeout
        try:
            await asyncio.wait_for(self._wait_for_assessments(), timeout)
        except TimeoutError:
            return await self.escalate("assessment_timeout", self.latest)
        if self.outcome is not None:
            return self.outcome
        assessment = self.latest
        if assessment is None or not assessment.can_clear:
            return await self.escalate("not_verified_low", assessment)
        check = self._db(
            checks.clear,
            self.check_id,
            assessment,
            ack_threshold=self.settings.clear_ack_threshold,
        )
        return self._set_outcome(check["state"])

    async def finish(self) -> str:
        """Call ended. Without a decision, the case goes to staff and the money stays paused."""
        if self._task and not self._task.done():
            self._task.cancel()
        if self.outcome is None:
            await self.escalate("call_ended_without_decision", self.latest)
        return self.outcome
