"""Risk assessment schemas, the citation guard and the level rule. Pure code: no model calls.

The model proposes (score, signals with evidence and citations, staff prompt, emotion cue).
Code decides: whether every citation and quote is real (the guard) and the risk level.
"""

import json
import unicodedata
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

SignalType = Literal[
    "authority_impersonation",
    "arrest_threat",
    "isolation_secrecy",
    "remote_access",
    "money_for_verification",
    "fake_documents",
    "illegal_activity_accusation",
    "urgency_pressure",
    "credential_request",
]

# Any one of these means "high": the core of the digital-arrest script.
CRITICAL_SIGNALS = frozenset(
    {
        "authority_impersonation",
        "arrest_threat",
        "isolation_secrecy",
        "remote_access",
        "money_for_verification",
    }
)
# Any one of these means at least "medium".
WARNING_SIGNALS = frozenset(
    {"fake_documents", "illegal_activity_accusation", "urgency_pressure", "credential_request"}
)

SIGNAL_DESCRIPTIONS = {
    "authority_impersonation": (
        "Someone claims to be police, CBI, ED, NCB, customs, RBI, TRAI/DoT, a court or another "
        "official agency."
    ),
    "arrest_threat": "Threat of arrest, 'digital arrest', a case, FIR or warrant against them.",
    "isolation_secrecy": (
        "Customer is kept on a video call, confined, or told not to tell family or the bank."
    ),
    "remote_access": "Customer was asked to install an app, share their screen or give access.",
    "money_for_verification": (
        "Customer was told to move money for verification, to a 'safe' or government account, "
        "or to settle or close a case."
    ),
    "fake_documents": "Customer received a warrant, summons, notice or letter that may be forged.",
    "illegal_activity_accusation": "Customer is accused of drugs in a parcel, money laundering, or "
    "misuse of their number, Aadhaar or account.",
    "urgency_pressure": "Pressure to act immediately; threats of account freeze or disconnection.",
    "credential_request": "Someone asked for an OTP, PIN, password, card or KYC details.",
}

EmotionCue = Literal["calm", "anxious", "fearful", "coached", "confused", "unclear"]


class Signal(BaseModel):
    type: SignalType
    evidence: str = Field(description="Exact words the customer said, copied from the transcript.")
    advisory_ids: list[str] = Field(description="Ids of advisories that cover this signal type.")


class ModelAssessment(BaseModel):
    """What the model must return (enforced as the model's response schema)."""

    score: float = Field(ge=0, le=1, description="Probability this is a scam, 0 to 1.")
    signals: list[Signal]
    staff_prompt: str = Field(description="One or two sentences of private advice for bank staff.")
    emotion_cue: EmotionCue


class Turn(BaseModel):
    speaker: Literal["kavach", "customer"]
    text: str = Field(max_length=2000)


class AssessmentRequest(BaseModel):
    """What the app sends to the Risk Specialist."""

    language: str = Field(default="hinglish", max_length=20)
    transfer: dict = Field(default_factory=dict)
    transcript: list[Turn] = Field(min_length=1, max_length=60)


class CitedAdvisory(BaseModel):
    id: str
    issuer: str
    title: str
    date: str
    url: str


class RiskAssessment(BaseModel):
    """What the Risk Specialist returns. `level` is decided by code, never by the model."""

    status: Literal["ok", "escalated"]
    level: Literal["low", "medium", "high"] | None
    score: float | None = None
    signals: list[Signal] = Field(default_factory=list)
    advisories: list[CitedAdvisory] = Field(default_factory=list)
    staff_prompt: str = ""
    emotion_cue: EmotionCue | None = None
    attempts: int = 0
    guard_errors: list[str] = Field(default_factory=list)

    @property
    def can_clear(self) -> bool:
        """Only a verified, low-risk assessment may let the voice agent clear a check."""
        return self.status == "ok" and self.level == "low"


# --- Advisory corpus ---------------------------------------------------------------------------

CORPUS_PATH = Path(__file__).with_name("advisories.json")


@cache
def corpus() -> dict[str, dict]:
    data = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
    return {a["id"]: a for a in data["advisories"]}


# --- Level rule --------------------------------------------------------------------------------


def decide_level(
    score: float, signals: list[Signal], *, high: float = 0.7, medium: float = 0.4
) -> Literal["low", "medium", "high"]:
    types = {s.type for s in signals}
    if score >= high or types & CRITICAL_SIGNALS:
        return "high"
    if score >= medium or types & WARNING_SIGNALS:
        return "medium"
    return "low"


# --- Citation guard ----------------------------------------------------------------------------


def normalize(text: str) -> str:
    """Casefold, drop punctuation, collapse whitespace. Works for Latin and Indic scripts."""
    kept = [" " if unicodedata.category(ch).startswith(("P", "Z")) else ch for ch in text]
    return " ".join("".join(kept).casefold().split())


def guard(assessment: ModelAssessment, request: AssessmentRequest) -> list[str]:
    """Return every reason to reject the assessment. An empty list means it passed.

    1. Every cited advisory exists in the corpus.
    2. Every cited advisory covers the signal's type.
    3. Every evidence quote appears in what the customer said (not in Kavach's own questions).
    """
    errors: list[str] = []
    advisories = corpus()
    customer_text = normalize(
        " ".join(t.text for t in request.transcript if t.speaker == "customer")
    )
    for i, signal in enumerate(assessment.signals):
        label = f"signal {i + 1} ({signal.type})"
        if not signal.advisory_ids:
            errors.append(f"{label}: no advisory cited")
        for advisory_id in signal.advisory_ids:
            advisory = advisories.get(advisory_id)
            if advisory is None:
                errors.append(f"{label}: advisory '{advisory_id}' is not in the corpus")
            elif signal.type not in advisory["covers"]:
                errors.append(f"{label}: advisory '{advisory_id}' does not cover {signal.type}")
        quote = normalize(signal.evidence)
        if len(quote) < 3:
            errors.append(f"{label}: evidence quote is empty or too short")
        elif quote not in customer_text:
            errors.append(f"{label}: evidence is not something the customer said")
    return errors


def finalize(assessment: ModelAssessment, attempts: int, **thresholds) -> RiskAssessment:
    """Build the verified result. Call only after guard() returned no errors."""
    advisories = corpus()
    cited = sorted({aid for s in assessment.signals for aid in s.advisory_ids})
    return RiskAssessment(
        status="ok",
        level=decide_level(assessment.score, assessment.signals, **thresholds),
        score=assessment.score,
        signals=assessment.signals,
        advisories=[
            CitedAdvisory(**{k: advisories[a][k] for k in CitedAdvisory.model_fields})
            for a in cited
        ],
        staff_prompt=assessment.staff_prompt,
        emotion_cue=assessment.emotion_cue,
        attempts=attempts,
    )


def escalated(attempts: int, errors: list[str]) -> RiskAssessment:
    """Fail safe: no verified assessment, so the check goes to staff and the money stays paused."""
    return RiskAssessment(
        status="escalated",
        level=None,
        staff_prompt="The Risk Specialist could not produce a verified assessment. Review the "
        "conversation yourself before any release.",
        attempts=attempts,
        guard_errors=errors,
    )


def parse_model_output(text: str) -> tuple[ModelAssessment | None, str]:
    """Parse the model's JSON. Returns (assessment, "") or (None, reason)."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`").removeprefix("json").strip()
    try:
        return ModelAssessment.model_validate_json(cleaned), ""
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first.get("loc", ()))
        return None, f"output does not match the schema ({where}: {first.get('msg')})"
