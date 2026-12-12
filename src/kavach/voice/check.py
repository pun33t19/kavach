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
import re
from collections.abc import Awaitable, Callable
from difflib import SequenceMatcher

from kavach import armor, risk_client
from kavach.bank import checks, store
from kavach.bank.service import BankError
from kavach.config import Settings
from kavach.risk.assessment import AssessmentRequest, RiskAssessment, Turn

log = logging.getLogger("kavach.voice")

CONTROL_PREFIX = "[KAVACH CONTROL]"
# A nudge from code when a noisy call drags on without a decision. It only asks the agent to use
# its tools; code still decides what clearing means (ticket #10 eval fix).
NUDGE_PREFIX = "[KAVACH DECIDE]"
NUDGE_CONSENT_AFTER = 3  # Kavach turns with no consent recorded
NUDGE_DECIDE_AFTER = 5  # Kavach turns after consent with no outcome
ECHO_SIMILARITY = 0.8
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
        screen=None,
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
        self._screen = screen or armor.screen
        self._screened = 0  # customer turns already screened by Model Armor
        self.screening_failed = False  # Model Armor could not screen a turn: no clear
        self.concern = False  # a verified medium or high in this call: never clear (ratchet)
        self._kavach_turns = 0
        self._kavach_turns_since_consent = 0
        self._nudged: set[str] = set()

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
        if speaker == "customer" and self._echoes_kavach(text):
            # Under speech-like noise the recognizer can "hear" Kavach's own question as the
            # customer's answer. It is not evidence, so it never reaches the Risk Specialist.
            log.info("check %s: dropped a customer turn that echoed Kavach", self.check_id)
            return
        self.turns.append(Turn(speaker=speaker, text=text[:2000]))
        if speaker == "kavach":
            self._after_kavach_turn()
        if speaker == "customer" and self.consent and self.outcome is None:
            self._request_assessment()

    def _echoes_kavach(self, text: str) -> bool:
        def norm(x: str) -> str:
            return re.sub(r"[\W_]+", "", x.lower())

        said = norm(text)
        if not said:
            return False
        recent = [t.text for t in self.turns if t.speaker == "kavach"][-2:]
        return any(
            norm(k) and SequenceMatcher(None, said, norm(k)).ratio() >= ECHO_SIMILARITY
            for k in recent
        )

    def _after_kavach_turn(self) -> None:
        """Noisy calls can stall: the agent keeps talking without using its tools. Nudge once."""
        self._kavach_turns += 1
        if self.consent:
            self._kavach_turns_since_consent += 1
        if self.outcome is not None:
            return
        if (
            self.consent is None
            and self._kavach_turns >= NUDGE_CONSENT_AFTER
            and self._customer_turns()
            and "consent" not in self._nudged
        ):
            self._nudged.add("consent")
            self._emit(
                "control",
                text=f"{NUDGE_PREFIX} If the customer has agreed to the questions, call "
                "record_consent with customer_agreed true now; if they refused, with false.",
            )
        elif (
            self.consent
            and self._kavach_turns_since_consent >= NUDGE_DECIDE_AFTER
            and "decide" not in self._nudged
        ):
            self._nudged.add("decide")
            self._emit(
                "control",
                text=f"{NUDGE_PREFIX} You have asked enough. Say the filler line and call "
                "clear_check now, then say the line for the outcome it returns.",
            )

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
            if await self._screen_new_turns():
                return  # an injection attempt: escalated, and the text never reaches the model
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
            if result.status == "ok" and result.level in ("medium", "high"):
                self.concern = True  # once concerned in this call, only staff can clear it
            self.latest = result
            self._assessed_customer_turns = customer_turns
            self._db(checks.save_assessment, self.check_id, result)
            self._emit(
                "assessment",
                status=result.status,
                level=result.level,
                emotion_cue=result.emotion_cue,
                signals=[s.type for s in result.signals],
                staff_prompt=result.staff_prompt,  # the phone socket strips this: staff only
            )
            if self.outcome is not None:
                # Decided while this ran (the agent escalated): keep it as evidence for staff
                # and show it on the call screen, but act on nothing.
                return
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

    async def _screen_new_turns(self) -> bool:
        """Model Armor on each customer turn not yet screened. True when one was blocked."""
        customer = [t for t in self.turns if t.speaker == "customer"]
        for turn in customer[self._screened :]:
            result = await self._screen(turn.text, self.settings)
            self._screened += 1
            if result.status == "unavailable":
                self.screening_failed = True
            elif result.status == "blocked":
                flag = {
                    "kind": "model_armor_blocked",
                    "filters": result.filters,
                    "quote": turn.text[:160],
                }
                self._db(checks.add_safety_flag, self.check_id, flag)
                self._emit("safety_flag", filters=result.filters)
                if self.outcome is None:
                    self._db(
                        checks.escalate, self.check_id, reason="model_armor_blocked", priority=True
                    )
                    self._set_outcome("escalated")
                    self._emit(
                        "control",
                        text=f"{CONTROL_PREFIX} Deliver the safe closing now, then stop asking "
                        "questions.",
                    )
                return True
        return False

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
        if self.screening_failed:  # an unscreened turn could carry an injection: never clear
            return await self.escalate("screening_unavailable", self.latest)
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
        if self.screening_failed:  # screened inside the assessment loop, so check again here
            return await self.escalate("screening_unavailable", self.latest)
        if self.concern:  # e.g. medium, medium, then low under noise: a person decides
            return await self.escalate("earlier_concern", self.latest)
        if self._db(checks.teller_saw_call, self.transfer["id"]):  # at the counter (ticket #7)
            return await self.escalate("teller_observed_on_call", self.latest)
        assessment = self.latest
        if assessment is None or not assessment.can_clear:
            return await self.escalate("not_verified_low", assessment)
        try:
            check = self._db(
                checks.clear,
                self.check_id,
                assessment,
                ack_threshold=self.settings.clear_ack_threshold,
            )
        except BankError:  # e.g. the customer tapped YES during this call: a person decides
            return await self.escalate("with_staff", assessment)
        return self._set_outcome(check["state"])

    async def finish(self) -> str:
        """Call ended. Without a decision, the case goes to staff and the money stays paused."""
        if self._task and not self._task.done():
            self._task.cancel()
        if self.outcome is None:
            await self.escalate("call_ended_without_decision", self.latest)
        return self.outcome
