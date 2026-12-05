"""Alerts: the senders (WhatsApp, SMS, email) and the message text.

Senders share one interface, and each says which channel it uses:
- MetaWhatsApp: Meta's WhatsApp Cloud API (live; status arrives on a webhook);
- TwilioWhatsApp: the Twilio WhatsApp sandbox (live to phones that joined the sandbox);
- TwilioSMS: SMS through Twilio (a trial reaches verified numbers only);
- Email: email over SMTP (e.g. Gmail with an app password);
- Outbox: no network; messages show on the demo panel. Used when nothing live is configured, and
  for the synthetic customers.

Phone numbers and email addresses are never logged. Texts never contain links: real fake-bank
messages usually do.
"""

import json
import logging
import re
import smtplib
from email.message import EmailMessage
from email.utils import formataddr
from typing import Protocol

import httpx

log = logging.getLogger("kavach.alerts")

# The trusted-contact alert (learner's decision). Native speakers must review the translations.
TRUSTED_CONTACT = {
    "en": "Demo Bank: A large transfer (about {amount}) from {who}'s account has been stopped "
    "for a safety check. People pretending to be police or CBI may be pressuring {customer}. Please "
    "call or visit {customer} now; real police never ask for money on calls. We will never ask you "
    "for money, an OTP or to click a link. To confirm this message, call your bank on {number} and "
    "quote case {case}. If any money has already been sent, call 1930.",
    "hinglish": "Demo Bank: {who} ke account se lagbhag {amount} ka ek bada transfer suraksha "
    "jaanch ke liye roka gaya hai. Ho sakta hai police ya CBI ban kar kuch log {customer} par dabav "
    "daal rahe hon. Kripya abhi unhe call karein ya milne jaayein; asli police kabhi call par paise "
    "nahi maangti. Hum kabhi aapse paise, OTP ya link click karne ko nahi kahenge. Is message ki "
    "pushti ke liye bank ko {number} par call karein aur case {case} batayein. Agar paise pehle hi "
    "bhej diye gaye hain, toh turant 1930 par call karein.",
    "hi": "डेमो बैंक: {who} के खाते से लगभग {amount} का एक बड़ा ट्रांसफ़र सुरक्षा जाँच के लिए रोका गया है। "
    "हो सकता है पुलिस या सीबीआई बनकर कुछ लोग {customer} पर दबाव डाल रहे हों। कृपया अभी उन्हें कॉल करें या "
    "मिलने जाएँ; असली पुलिस कभी कॉल पर पैसे नहीं माँगती। हम कभी आपसे पैसे, ओटीपी या लिंक पर क्लिक करने को "
    "नहीं कहेंगे। इस संदेश की पुष्टि के लिए बैंक को {number} पर कॉल करें और केस {case} बताएँ। अगर पैसे पहले "
    "ही भेजे जा चुके हैं, तो तुरंत 1930 पर कॉल करें।",
    "ta": "டெமோ வங்கி: {who} அவர்களின் கணக்கிலிருந்து சுமார் {amount} பெரிய பரிமாற்றம் பாதுகாப்புச் "
    "சோதனைக்காக நிறுத்தப்பட்டுள்ளது. காவல்துறை அல்லது சிபிஐ என்று சொல்லிக்கொண்டு சிலர் {customer} "
    "அவர்களை அழுத்தலாம். தயவுசெய்து இப்போதே அவர்களை அழையுங்கள் அல்லது நேரில் செல்லுங்கள்; உண்மையான "
    "காவல்துறை அழைப்பில் பணம் கேட்பதில்லை. நாங்கள் ஒருபோதும் உங்களிடம் பணம், OTP அல்லது இணைப்பைக் "
    "கிளிக் செய்யச் சொல்ல மாட்டோம். இந்தச் செய்தியை உறுதிப்படுத்த {number} என்ற எண்ணில் வங்கியை அழைத்து "
    "வழக்கு {case} எனக் கூறுங்கள். பணம் ஏற்கனவே அனுப்பப்பட்டிருந்தால், உடனே 1930 ஐ அழையுங்கள்.",
    "te": "డెమో బ్యాంక్: {who} గారి ఖాతా నుండి సుమారు {amount} పెద్ద బదిలీ భద్రతా తనిఖీ కోసం ఆపబడింది. "
    "పోలీసులు లేదా సీబీఐ అని చెప్పుకునే కొందరు {customer} గారిపై ఒత్తిడి తెస్తుండవచ్చు. దయచేసి ఇప్పుడే వారికి "
    "కాల్ చేయండి లేదా కలవండి; నిజమైన పోలీసులు కాల్‌లో డబ్బు అడగరు. మేము ఎప్పుడూ మిమ్మల్ని డబ్బు, OTP లేదా "
    "లింక్ క్లిక్ చేయమని అడగము. ఈ సందేశాన్ని నిర్ధారించుకోవడానికి {number} కు బ్యాంక్‌కు కాల్ చేసి కేసు "
    "{case} చెప్పండి. డబ్బు ఇప్పటికే పంపబడి ఉంటే, వెంటనే 1930 కు కాల్ చేయండి.",
    "mr": "डेमो बँक: {who} यांच्या खात्यातून सुमारे {amount} चा एक मोठा व्यवहार सुरक्षा तपासणीसाठी "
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


# What the account holder is to their trusted contact (learner's decision), chosen from a fixed list
# when joining: the alert then says "your father Suresh". The direction avoids flipping "son" into
# "father", and each choice carries its own gender, which Hindi, Marathi and Telugu need. A fixed
# list keeps typed text out of bank alerts. Native speakers must review the translations.
RELATIONS = {
    "father": {
        "en": "your father",
        "hinglish": "aapke papa",
        "hi": "आपके पिताजी",
        "ta": "உங்கள் அப்பா",
        "te": "మీ నాన్న",
        "mr": "तुमचे वडील",
    },
    "mother": {
        "en": "your mother",
        "hinglish": "aapki mummy",
        "hi": "आपकी माँ",
        "ta": "உங்கள் அம்மா",
        "te": "మీ అమ్మ",
        "mr": "तुमची आई",
    },
    "husband": {
        "en": "your husband",
        "hinglish": "aapke pati",
        "hi": "आपके पति",
        "ta": "உங்கள் கணவர்",
        "te": "మీ భర్త",
        "mr": "तुमचे पती",
    },
    "wife": {
        "en": "your wife",
        "hinglish": "aapki patni",
        "hi": "आपकी पत्नी",
        "ta": "உங்கள் மனைவி",
        "te": "మీ భార్య",
        "mr": "तुमची पत्नी",
    },
    "son": {
        "en": "your son",
        "hinglish": "aapke bete",
        "hi": "आपके बेटे",
        "ta": "உங்கள் மகன்",
        "te": "మీ కుమారుడు",
        "mr": "तुमचा मुलगा",
    },
    "daughter": {
        "en": "your daughter",
        "hinglish": "aapki beti",
        "hi": "आपकी बेटी",
        "ta": "உங்கள் மகள்",
        "te": "మీ కుమార్తె",
        "mr": "तुमची मुलगी",
    },
    "brother": {
        "en": "your brother",
        "hinglish": "aapke bhai",
        "hi": "आपके भाई",
        "ta": "உங்கள் சகோதரர்",
        "te": "మీ సోదరుడు",
        "mr": "तुमचा भाऊ",
    },
    "sister": {
        "en": "your sister",
        "hinglish": "aapki behen",
        "hi": "आपकी बहन",
        "ta": "உங்கள் சகோதரி",
        "te": "మీ సోదరి",
        "mr": "तुमची बहीण",
    },
    "grandfather": {
        "en": "your grandfather",
        "hinglish": "aapke dada/nana ji",
        "hi": "आपके दादाजी/नानाजी",
        "ta": "உங்கள் தாத்தா",
        "te": "మీ తాతయ్య",
        "mr": "तुमचे आजोबा",
    },
    "grandmother": {
        "en": "your grandmother",
        "hinglish": "aapki dadi/nani ji",
        "hi": "आपकी दादीजी/नानीजी",
        "ta": "உங்கள் பாட்டி",
        "te": "మీ నానమ్మ/అమ్మమ్మ",
        "mr": "तुमची आजी",
    },
    "friend_male": {
        "en": "your friend",
        "hinglish": "aapke dost",
        "hi": "आपके मित्र",
        "ta": "உங்கள் நண்பர்",
        "te": "మీ స్నేహితుడు",
        "mr": "तुमचा मित्र",
    },
    "friend_female": {
        "en": "your friend",
        "hinglish": "aapki dost",
        "hi": "आपकी मित्र",
        "ta": "உங்கள் தோழி",
        "te": "మీ స్నేహితురాలు",
        "mr": "तुमची मैत्रीण",
    },
}


def relation_phrase(relation: str | None, language: str = "en") -> str | None:
    """'your father' in the contact's language, or None when no relation was given."""
    phrases = RELATIONS.get(relation or "")
    return phrases.get(language, phrases["en"]) if phrases else None


def trusted_contact_text(language: str, *, customer: str, relation: str | None = None, **fields):
    """The first mention becomes "your father Suresh"; without a relation, just the name."""
    phrase = relation_phrase(relation, language)
    who = f"{phrase} {customer}" if phrase else customer
    template = TRUSTED_CONTACT.get(language, TRUSTED_CONTACT["en"])
    return template.format(who=who, customer=customer, **fields)


def trusted_contact_subject(relation: str | None) -> str:
    """Email subject (English, like the other subjects)."""
    phrase = relation_phrase(relation)
    if not phrase:
        return EMAIL_SUBJECTS["trusted_contact"]
    return f"Demo Bank: {phrase}'s transfer was stopped for a safety check"


def packet_customer(name: str, relation: str | None) -> str:
    """'Suresh (your father)' in the packet summary sent to the trusted contact."""
    phrase = relation_phrase(relation)
    return f"{name} ({phrase})" if phrase else name


def mask(address: str) -> str:
    """+919812345678 -> •••••78; priya@gmail.com -> p•••@gmail.com."""
    if "@" in address:
        user, _, domain = address.partition("@")
        return f"{user[:1]}•••@{domain}"
    digits = [c for c in address if c.isdigit()]
    return "•••••" + "".join(digits[-2:]) if digits else "•••••"


EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def valid_email(address: str) -> bool:
    return len(address) <= 254 and EMAIL_PATTERN.fullmatch(address) is not None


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
    channel: str  # "whatsapp", "sms" or "email": decides whether `to` is a phone or an email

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
    channel = "outbox"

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
    channel = "whatsapp"

    def __init__(
        self, account_sid: str, auth_token: str, from_: str, templates: dict | None = None
    ):
        from twilio.rest import Client

        self._client = Client(account_sid, auth_token)
        self._from = self._address(from_)
        self._templates = {k: v for k, v in (templates or {}).items() if v}
        self._hints = HINTS

    def _address(self, phone: str) -> str:
        return whatsapp_address(phone.removeprefix("whatsapp:"))  # "+1 415 …" -> whatsapp:+1415…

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
                from_=self._from, to=self._address(to), **self._content(kind, body, fields)
            )
            return message.sid, message.status or "queued", None
        except TwilioRestException as exc:
            log.warning("Twilio send failed with code %s", exc.code)  # never log the number
            return None, "failed", explain(exc.code, hints=self._hints)

    def status(self, provider_id: str) -> tuple[str, str | None]:
        from twilio.base.exceptions import TwilioRestException

        try:
            message = self._client.messages(provider_id).fetch()
            error = explain(message.error_code, hints=self._hints) if message.error_code else None
            return message.status, error
        except TwilioRestException as exc:
            log.warning("Twilio status check failed with code %s", exc.code)
            return "unknown", None


class TwilioSMS(TwilioWhatsApp):
    """Plain SMS through Twilio. Same client and status polling as WhatsApp, no templates."""

    name = "twilio_sms"
    channel = "sms"

    def __init__(self, account_sid: str, auth_token: str, from_: str):
        super().__init__(account_sid, auth_token, from_)
        self._hints = SMS_HINTS

    def _address(self, phone: str) -> str:
        return whatsapp_address(phone).removeprefix("whatsapp:")  # E.164


EMAIL_SUBJECTS = {
    "registration_code": "Demo Bank verification code",
    "trusted_contact": "Demo Bank: a transfer was stopped for a safety check",
    "packet": "Demo Bank: details for a cybercrime complaint",
}
EMAIL_FOOTER = (
    "\n\n--\nSent by the Kavach hackathon demo. Demo Bank is not a real bank; this message was sent "
    "because this address was entered when joining the demo."
)


class Email:
    """Email over SMTP with TLS (Gmail: smtp.gmail.com:465 and an app password). There is no
    delivery tracking: "sent" means the mail server accepted the message."""

    name = "email"
    channel = "email"

    def __init__(self, host: str, port: int, user: str, password: str, from_name: str):
        self._host, self._port = host, port
        self._user, self._password = user, password
        self._from = formataddr((from_name, user))

    def send(
        self, to: str, body: str, *, kind: str = "", fields: dict | None = None
    ) -> tuple[str | None, str, str | None]:
        if not valid_email(to):
            return None, "failed", "This email address is not valid."
        message = EmailMessage()
        message["From"] = self._from
        message["To"] = to
        subject = (fields or {}).get("subject") or EMAIL_SUBJECTS.get(kind, "Demo Bank")
        message["Subject"] = subject
        message.set_content(body + EMAIL_FOOTER)
        try:
            with smtplib.SMTP_SSL(self._host, self._port, timeout=15) as smtp:
                smtp.login(self._user, self._password)
                smtp.send_message(message)
        except smtplib.SMTPAuthenticationError:
            log.warning("Email sign-in failed")  # never log addresses or the password
            return None, "failed", "Email sign-in failed: check KAVACH_EMAIL_APP_PASSWORD."
        except smtplib.SMTPRecipientsRefused:
            return None, "failed", "The mail server refused this email address."
        except (smtplib.SMTPException, OSError) as exc:
            log.warning("Email send failed: %s", type(exc).__name__)
            return None, "failed", "The email could not be sent. Try again."
        return None, "sent", None

    def status(self, provider_id: str) -> tuple[str, str | None]:
        raise NotImplementedError("Email has no delivery tracking")


class MetaWhatsApp:
    """Meta's WhatsApp Cloud API. Plain text is allowed for 24 hours after the phone last messaged
    the business number. Meta pushes delivery status to /api/whatsapp/webhook; there is nothing to
    poll, so a message stays "queued" here until the webhook says otherwise."""

    name = "meta"
    channel = "whatsapp"

    def __init__(self, token: str, phone_number_id: str, version: str, client=None):
        self._url = f"https://graph.facebook.com/{version}/{phone_number_id}/messages"
        self._headers = {"Authorization": f"Bearer {token}"}
        self._client = client or httpx.Client(timeout=10)

    def send(
        self, to: str, body: str, *, kind: str = "", fields: dict | None = None
    ) -> tuple[str | None, str, str | None]:
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": whatsapp_address(to).removeprefix("whatsapp:"),  # E.164 with the "+"
            "type": "text",
            "text": {"preview_url": False, "body": body},
        }
        try:
            response = self._client.post(self._url, headers=self._headers, json=payload)
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            log.warning("Meta send failed: %s", type(exc).__name__)  # never log the number
            return None, "failed", "WhatsApp could not be reached. Try again."
        messages = data.get("messages") if isinstance(data, dict) else None
        if response.is_error or not messages:
            code = (data.get("error") or {}).get("code") if isinstance(data, dict) else None
            log.warning("Meta send failed with code %s", code)
            return None, "failed", explain(code, "Meta")
        return messages[0]["id"], "queued", None

    def status(self, provider_id: str) -> tuple[str, str | None]:
        raise NotImplementedError("Meta pushes delivery status to the webhook")


# Errors with a fix someone at the demo can act on. Twilio's and Meta's codes don't overlap.
HINTS = {
    63015: SANDBOX_HINT,  # the number never joined the sandbox
    63016: SANDBOX_HINT,  # outside the 24-hour session window
    21608: TRIAL_HINT,
    21654: TEMPLATE_HINT,
    131030: "This number is not on the Meta test number's recipient list: add it under WhatsApp > "
    "API Setup in Meta's dashboard (up to 5 numbers).",
    131047: "More than 24 hours since this phone last messaged the bank's WhatsApp number: ask "
    'them to send "Hi" to it again.',
    131026: "WhatsApp could not deliver to this number (not on WhatsApp, or an old app version).",
    190: "The WhatsApp access token has expired: create a new one (a System User token does not "
    "expire) and redeploy.",
}


# Twilio's SMS errors (some codes mean something else on WhatsApp, e.g. 21608).
SMS_HINTS = {
    21608: "Twilio trial: this number is not verified. Add it in Twilio under Phone Numbers > "
    "Verified Caller IDs, then send again.",
    21408: "SMS to this country is switched off: enable it in Twilio under Messaging > Settings > "
    "Geo permissions.",
    21211: "This is not a valid mobile number for SMS.",
    21610: "This number replied STOP to the bank's SMS; it must send START to receive them again.",
    30003: "The phone could not be reached by SMS (switched off or out of coverage).",
    30005: "The mobile network does not know this number.",
    30006: "This number cannot receive SMS (a landline, or the network refused it).",
    30007: "The mobile network filtered this SMS (common for international senders in India).",
}


def explain(code, provider: str = "Twilio", hints: dict | None = None) -> str:
    try:
        return (HINTS if hints is None else hints)[int(code)]
    except (KeyError, TypeError, ValueError):
        return f"Delivery failed ({provider} error {code})"


def senders_from_settings(settings) -> list[Sender]:
    """Every live channel that is configured. Empty means the demo outbox only."""
    senders: list[Sender] = []
    twilio = settings.twilio_account_sid and settings.twilio_auth_token
    if settings.meta_access_token and settings.meta_phone_number_id:
        senders.append(
            MetaWhatsApp(
                settings.meta_access_token,
                settings.meta_phone_number_id,
                settings.meta_graph_version,
            )
        )
    elif twilio and settings.twilio_whatsapp_from:
        senders.append(
            TwilioWhatsApp(
                settings.twilio_account_sid,
                settings.twilio_auth_token,
                settings.twilio_whatsapp_from,
                templates={
                    "registration_code": settings.twilio_template_code,
                    "trusted_contact": settings.twilio_template_alert,
                    "packet": settings.twilio_template_packet,
                },
            )
        )
    if twilio and settings.twilio_sms_from:
        senders.append(
            TwilioSMS(
                settings.twilio_account_sid, settings.twilio_auth_token, settings.twilio_sms_from
            )
        )
    if settings.email_user and settings.email_app_password:
        senders.append(
            Email(
                settings.email_smtp_host,
                settings.email_smtp_port,
                settings.email_user,
                settings.email_app_password,
                settings.email_from_name,
            )
        )
    return senders
