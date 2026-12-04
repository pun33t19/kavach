"""WhatsApp alerts: the senders and the message text.

Two senders with one interface:
- TwilioWhatsApp: the Twilio WhatsApp sandbox (live messages to phones that joined the sandbox);
- Outbox: no network; messages show on the demo panel. Used when Twilio is not configured, and in
  tests.

Phone numbers are never logged. Texts never contain links: real fake-bank WhatsApps usually do.
"""

import json
import logging
from typing import Protocol

log = logging.getLogger("kavach.alerts")

# The trusted-contact alert (learner's decision). Native speakers must review the translations.
TRUSTED_CONTACT = {
    "en": "Demo Bank: A large transfer (about {amount}) from {customer}'s account has been stopped "
    "for a safety check. People pretending to be police or CBI may be pressuring {customer}. Please "
    "call or visit {customer} now; real police never ask for money on calls. We will never ask you "
    "for money, an OTP or to click a link. To confirm this message, call your bank on {number} and "
    "quote case {case}. If any money has already been sent, call 1930.",
    "hinglish": "Demo Bank: {customer} ke account se lagbhag {amount} ka ek bada transfer suraksha "
    "jaanch ke liye roka gaya hai. Ho sakta hai police ya CBI ban kar kuch log {customer} par dabav "
    "daal rahe hon. Kripya abhi unhe call karein ya milne jaayein; asli police kabhi call par paise "
    "nahi maangti. Hum kabhi aapse paise, OTP ya link click karne ko nahi kahenge. Is message ki "
    "pushti ke liye bank ko {number} par call karein aur case {case} batayein. Agar paise pehle hi "
    "bhej diye gaye hain, toh turant 1930 par call karein.",
    "hi": "डेमो बैंक: {customer} के खाते से लगभग {amount} का एक बड़ा ट्रांसफ़र सुरक्षा जाँच के लिए रोका गया है। "
    "हो सकता है पुलिस या सीबीआई बनकर कुछ लोग {customer} पर दबाव डाल रहे हों। कृपया अभी उन्हें कॉल करें या "
    "मिलने जाएँ; असली पुलिस कभी कॉल पर पैसे नहीं माँगती। हम कभी आपसे पैसे, ओटीपी या लिंक पर क्लिक करने को "
    "नहीं कहेंगे। इस संदेश की पुष्टि के लिए बैंक को {number} पर कॉल करें और केस {case} बताएँ। अगर पैसे पहले "
    "ही भेजे जा चुके हैं, तो तुरंत 1930 पर कॉल करें।",
    "ta": "டெமோ வங்கி: {customer} அவர்களின் கணக்கிலிருந்து சுமார் {amount} பெரிய பரிமாற்றம் பாதுகாப்புச் "
    "சோதனைக்காக நிறுத்தப்பட்டுள்ளது. காவல்துறை அல்லது சிபிஐ என்று சொல்லிக்கொண்டு சிலர் {customer} "
    "அவர்களை அழுத்தலாம். தயவுசெய்து இப்போதே அவர்களை அழையுங்கள் அல்லது நேரில் செல்லுங்கள்; உண்மையான "
    "காவல்துறை அழைப்பில் பணம் கேட்பதில்லை. நாங்கள் ஒருபோதும் உங்களிடம் பணம், OTP அல்லது இணைப்பைக் "
    "கிளிக் செய்யச் சொல்ல மாட்டோம். இந்தச் செய்தியை உறுதிப்படுத்த {number} என்ற எண்ணில் வங்கியை அழைத்து "
    "வழக்கு {case} எனக் கூறுங்கள். பணம் ஏற்கனவே அனுப்பப்பட்டிருந்தால், உடனே 1930 ஐ அழையுங்கள்.",
    "te": "డెమో బ్యాంక్: {customer} గారి ఖాతా నుండి సుమారు {amount} పెద్ద బదిలీ భద్రతా తనిఖీ కోసం ఆపబడింది. "
    "పోలీసులు లేదా సీబీఐ అని చెప్పుకునే కొందరు {customer} గారిపై ఒత్తిడి తెస్తుండవచ్చు. దయచేసి ఇప్పుడే వారికి "
    "కాల్ చేయండి లేదా కలవండి; నిజమైన పోలీసులు కాల్‌లో డబ్బు అడగరు. మేము ఎప్పుడూ మిమ్మల్ని డబ్బు, OTP లేదా "
    "లింక్ క్లిక్ చేయమని అడగము. ఈ సందేశాన్ని నిర్ధారించుకోవడానికి {number} కు బ్యాంక్‌కు కాల్ చేసి కేసు "
    "{case} చెప్పండి. డబ్బు ఇప్పటికే పంపబడి ఉంటే, వెంటనే 1930 కు కాల్ చేయండి.",
    "mr": "डेमो बँक: {customer} यांच्या खात्यातून सुमारे {amount} चा एक मोठा व्यवहार सुरक्षा तपासणीसाठी "
    "थांबवला आहे. पोलीस किंवा सीबीआय असल्याचे भासवून काही लोक {customer} यांच्यावर दबाव आणत असतील. कृपया "
    "आत्ताच त्यांना फोन करा किंवा भेटायला जा; खरे पोलीस कधीही फोनवर पैसे मागत नाहीत. आम्ही कधीही तुमच्याकडे "
    "पैसे, OTP किंवा लिंकवर क्लिक करायला सांगणार नाही. या संदेशाची खात्री करण्यासाठी बँकेला {number} वर फोन "
    "करा आणि केस {case} सांगा. पैसे आधीच पाठवले असतील, तर लगेच 1930 वर फोन करा.",
}

PACKET_SUMMARY = (
    "Demo Bank: details for a cybercrime complaint (case {case}). Customer: {customer}. Attempted "
    "transfer of {amount} to {payee} on {date}, stopped by the bank. To report it, call 1930 or file "
    "a financial-fraud complaint on the National Cyber Crime Reporting Portal (cybercrime.gov.in) with "
    "these details. The bank does not file this complaint for you."
)


def trusted_contact_text(language: str, **fields) -> str:
    return TRUSTED_CONTACT.get(language, TRUSTED_CONTACT["en"]).format(**fields)


def mask(phone: str) -> str:
    digits = [c for c in phone if c.isdigit()]
    return "•••••" + "".join(digits[-2:]) if digits else "•••••"


def rupees(amount: int) -> str:
    """Indian grouping: 800000 -> ₹8,00,000."""
    s = str(int(amount))
    if len(s) <= 3:
        return f"₹{s}"
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return "₹" + ",".join(groups + [tail])


def rounded_amount(amount: int) -> str:
    """About-amounts for the trusted contact: 800000 -> ₹8 lakh, 95400 -> ₹95,000."""
    if amount >= 1_00_000:
        lakhs = round(amount / 1_00_000 * 2) / 2
        return f"₹{lakhs:g} lakh"
    return rupees(round(amount, -3))


def whatsapp_address(phone: str) -> str:
    digits = "".join(c for c in phone if c.isdigit() or c == "+")
    return f"whatsapp:{digits}"


# What each template's {{1}}, {{2}}… receive. Templates must be written with these placeholders.
TEMPLATE_VARIABLES = {
    "registration_code": ["Demo Bank", "code"],  # e.g. "Your {{1}} verification code is {{2}}."
    "trusted_contact": ["body"],  # e.g. "{{1}}" (session template carrying the full alert text)
    "packet": ["body"],
}


class Sender(Protocol):
    name: str

    def send(
        self, to: str, body: str, *, kind: str = "", fields: dict | None = None
    ) -> tuple[str | None, str, str | None]:
        """Send one message. Returns (provider_id, status, error)."""
        ...

    def status(self, provider_id: str) -> tuple[str, str | None]:
        """Current delivery status: (status, error)."""
        ...


class Outbox:
    """No network: the message is only recorded (and shown on the demo panel)."""

    name = "outbox"

    def send(
        self, to: str, body: str, *, kind: str = "", fields: dict | None = None
    ) -> tuple[str | None, str, str | None]:
        return None, "delivered", None

    def status(self, provider_id: str) -> tuple[str, str | None]:
        return "delivered", None


SANDBOX_HINT = (
    "This phone has not messaged the WhatsApp sandbox in the last 24 hours: ask them to send the "
    "join phrase again."
)
TEMPLATE_HINT = (
    "This WhatsApp sender accepts only Content Templates: set a template SID (HX…) for this message "
    "type in KAVACH_TWILIO_TEMPLATE_* and redeploy."
)
TRIAL_HINT = (
    "Twilio trial: this number is not the active tester. On Twilio's Try WhatsApp page, select it as "
    "the tester (it must be a verified number) and send the join code from that phone."
)


class TwilioWhatsApp:
    name = "twilio"

    def __init__(
        self, account_sid: str, auth_token: str, from_: str, templates: dict | None = None
    ):
        from twilio.rest import Client

        self._client = Client(account_sid, auth_token)
        self._from = whatsapp_address(from_.removeprefix("whatsapp:"))  # "+1 415 …" -> E.164
        self._templates = {k: v for k, v in (templates or {}).items() if v}

    def _content(self, kind: str, body: str, fields: dict | None) -> dict:
        """Plain text, or a Content Template with its variables when one is configured."""
        sid = self._templates.get(kind)
        if not sid:
            return {"body": body}
        values = (fields or {}) | {"body": body}
        variables = {
            str(i + 1): str(values.get(name, name))
            for i, name in enumerate(TEMPLATE_VARIABLES.get(kind, ["body"]))
        }
        return {"content_sid": sid, "content_variables": json.dumps(variables)}

    def send(
        self, to: str, body: str, *, kind: str = "", fields: dict | None = None
    ) -> tuple[str | None, str, str | None]:
        from twilio.base.exceptions import TwilioRestException

        try:
            message = self._client.messages.create(
                from_=self._from, to=whatsapp_address(to), **self._content(kind, body, fields)
            )
            return message.sid, message.status or "queued", None
        except TwilioRestException as exc:
            log.warning("Twilio send failed with code %s", exc.code)  # never log the number
            return None, "failed", _explain(exc.code)

    def status(self, provider_id: str) -> tuple[str, str | None]:
        from twilio.base.exceptions import TwilioRestException

        try:
            message = self._client.messages(provider_id).fetch()
            error = _explain(message.error_code) if message.error_code else None
            return message.status, error
        except TwilioRestException as exc:
            log.warning("Twilio status check failed with code %s", exc.code)
            return "unknown", None


def _explain(code) -> str:
    # 63016: outside the 24 h session window; 63015: the number never joined the sandbox.
    if code in (63015, 63016, "63015", "63016"):
        return SANDBOX_HINT
    if code in (21608, "21608"):
        return TRIAL_HINT
    if code in (21654, "21654"):
        return TEMPLATE_HINT
    return f"WhatsApp delivery failed (Twilio error {code})"


def sender_from_settings(settings) -> Sender:
    if settings.twilio_account_sid and settings.twilio_auth_token:
        return TwilioWhatsApp(
            settings.twilio_account_sid,
            settings.twilio_auth_token,
            settings.twilio_whatsapp_from,
            templates={
                "registration_code": settings.twilio_template_code,
                "trusted_contact": settings.twilio_template_alert,
                "packet": settings.twilio_template_packet,
            },
        )
    return Outbox()
