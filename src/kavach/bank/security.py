"""Passwords, signed tokens and role rules for staff sign-off.

Pure functions only: no database, no HTTP. The same `sign`/`unsign` pair produces several kinds of
token, each with its own key derived from KAVACH_SIGNING_KEY:

- the staff session cookie (who is signed in),
- the confirmation token (one staff decision on one case, single use, short expiry),
- the customer device cookie (which customer a registered phone belongs to), and
- the back-office agent credential (read-only access to cases for the fraud team's agent).

Separate keys mean no token can be passed off as another kind.
"""

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass

# People. Only these roles can sign in to the staff console.
STAFF_ROLES = frozenset({"teller", "branch_manager", "fraud_ops"})

# Software. Our code gives each agent one of these roles when it is built (tickets 05, 06, 11).
# The model never chooses its role, and none of these roles appears in ACTION_ROLES.
AGENT_ROLES = frozenset({"voice_agent", "back_office_agent"})

# Which roles may confirm each action on a hold.
ACTION_ROLES = {
    "hold": frozenset({"teller", "branch_manager", "fraud_ops"}),
    "release": frozenset({"branch_manager", "fraud_ops"}),
    # A large transfer that Kavach verified as low risk still needs one staff acknowledgement.
    "ack_clear": frozenset({"teller", "branch_manager", "fraud_ops"}),
}

PURPOSE_SESSION = "kavach/staff-session/v1"
PURPOSE_CONFIRM = "kavach/confirmation-token/v1"
PURPOSE_DEVICE = "kavach/customer-device/v1"
PURPOSE_OTP = "kavach/registration-code/v1"
PURPOSE_AGENT = "kavach/back-office-agent/v1"

_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


@dataclass(frozen=True)
class Keys:
    session: bytes
    confirm: bytes
    device: bytes
    otp: bytes
    agent: bytes

    @classmethod
    def from_signing_key(cls, signing_key: str) -> "Keys":
        return cls(
            session=derive_key(signing_key, PURPOSE_SESSION),
            confirm=derive_key(signing_key, PURPOSE_CONFIRM),
            device=derive_key(signing_key, PURPOSE_DEVICE),
            otp=derive_key(signing_key, PURPOSE_OTP),
            agent=derive_key(signing_key, PURPOSE_AGENT),
        )


def derive_key(signing_key: str, purpose: str) -> bytes:
    """One secret in configuration, a different key per purpose."""
    return hmac.new(signing_key.encode(), purpose.encode(), hashlib.sha256).digest()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return hmac.compare_digest(digest.hex(), digest_hex)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _mac(key: bytes, body: str) -> str:
    return _b64(hmac.new(key, body.encode(), hashlib.sha256).digest())


def sign(payload: dict, key: bytes) -> str:
    """Encode `payload` as `<base64 json>.<base64 HMAC-SHA256>`. Include an `exp` (unix seconds)."""
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    return f"{body}.{_mac(key, body)}"


def unsign(token: str, key: bytes, now: float | None = None) -> dict | None:
    """Return the payload if the signature is valid and `exp` is in the future, else None."""
    try:
        body, mac = token.split(".")
        if not hmac.compare_digest(mac, _mac(key, body)):
            return None
        payload = json.loads(_unb64(body))
    except (ValueError, TypeError):  # bad shape, bad base64, bad UTF-8 or bad JSON
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    if not isinstance(exp, int | float) or exp <= (time.time() if now is None else now):
        return None
    return payload


def new_token_id() -> str:
    return secrets.token_urlsafe(16)


def agent_credential(keys: Keys, role: str, days: int, now: float | None = None) -> str:
    """A credential for one software agent. Only agent roles: a staff role here is a bug."""
    if role not in AGENT_ROLES:
        raise ValueError(f"not an agent role: {role}")
    issued = int(time.time() if now is None else now)
    return sign(
        {"typ": "agent", "role": role, "iat": issued, "exp": issued + days * 86400}, keys.agent
    )
