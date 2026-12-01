"""Web Push for the bank call: VAPID keys, the lock-screen text and the sender.

Only Kavach can push to a subscribed phone: every push is signed with our VAPID private key
(KAVACH_VAPID_PRIVATE_KEY, a raw P-256 key in base64url). The public key is derived from it and
handed to the browser when it subscribes.
"""

import json
import logging
from typing import Protocol

import requests
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid
from py_vapid.utils import b64urlencode
from pywebpush import WebPushException, webpush

log = logging.getLogger("kavach.push")

# What shows on a lock screen. The scammer may be watching the victim's screen, so the text sounds
# routine: no amount, no payee, no "fraud", "scam" or "police". Details appear only inside the app.
# Native speakers must review the translations before the demo.
NOTIFICATION_TITLE = "Demo Bank"
NOTIFICATION_BODY = {
    "en": "Your transfer needs one quick confirmation",
    "hinglish": "Aapke transfer ke liye ek chhota confirmation chahiye",
    "hi": "आपके ट्रांसफ़र के लिए एक छोटी-सी पुष्टि ज़रूरी है",
    "ta": "உங்கள் பணப் பரிமாற்றத்திற்கு ஒரு சிறிய உறுதிப்படுத்தல் தேவை",
    "te": "మీ బదిలీకి ఒక చిన్న నిర్ధారణ అవసరం",
    "mr": "तुमच्या ट्रान्सफरसाठी एक छोटी पुष्टी आवश्यक आहे",
}

# Push services we will POST to. A subscription pointing anywhere else is refused, so a registered
# device cannot make our server call internal or arbitrary URLs.
PUSH_SERVICE_HOSTS = (
    "fcm.googleapis.com",  # Chrome, Android
    "push.apple.com",  # Safari, iOS (web.push.apple.com)
    "push.services.mozilla.com",  # Firefox
    "notify.windows.com",  # Edge on Windows
)

PUSH_TIMEOUT_SECONDS = 4
PUSH_TTL_SECONDS = 300  # a bank call is only useful for a few minutes


def notification_body(language: str) -> str:
    return NOTIFICATION_BODY.get(language, NOTIFICATION_BODY["en"])


def is_push_service(host: str) -> bool:
    host = host.lower()
    return any(host == h or host.endswith("." + h) for h in PUSH_SERVICE_HOSTS)


def generate_private_key() -> str:
    """A new VAPID private key, as stored in KAVACH_VAPID_PRIVATE_KEY."""
    key = ec.generate_private_key(ec.SECP256R1())
    return b64urlencode(key.private_numbers().private_value.to_bytes(32, "big"))


def public_key_from_private(private_key: str) -> str:
    """The browser's `applicationServerKey`: the uncompressed public point, base64url."""
    public = Vapid.from_raw(private_key.encode()).public_key
    return b64urlencode(public.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))


class Sender(Protocol):
    def send(self, subscription: dict, payload: dict, subject: str) -> str:
        """Deliver one push. Returns "sent", "gone" (subscription expired) or "failed"."""
        ...


class WebPushSender:
    def __init__(self, private_key: str):
        self._vapid = Vapid.from_raw(private_key.encode())

    def send(self, subscription: dict, payload: dict, subject: str) -> str:
        try:
            webpush(
                subscription_info=subscription,
                data=json.dumps(payload),
                vapid_private_key=self._vapid,
                vapid_claims={"sub": subject},  # fresh dict: webpush adds aud and exp to it
                timeout=PUSH_TIMEOUT_SECONDS,
                ttl=PUSH_TTL_SECONDS,
                headers={"Urgency": "high"},
            )
            return "sent"
        except WebPushException as exc:
            status = getattr(exc.response, "status_code", None)
            if status in (404, 410):
                return "gone"
            log.warning("Push failed with status %s", status)
            return "failed"
        except requests.RequestException as exc:
            log.warning("Push failed: %s", type(exc).__name__)
            return "failed"
