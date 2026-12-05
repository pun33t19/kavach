"""Synthetic voices from Google Cloud Text-to-Speech (Chirp 3 HD), cached on disk.

Every language uses the same voice family, so no language gets a better-sounding speaker. Audio is
requested at 8 kHz, the phone-line rate. The cache (eval/cache/tts, git-ignored) means each line is
synthesised once, however often the eval runs.
"""

import base64
import hashlib
import io
import wave
from pathlib import Path

import google.auth
import google.auth.transport.requests
import httpx

from kavach.evalvoice.audio import RATE, from_pcm16

URL = "https://texttospeech.googleapis.com/v1/text:synthesize"
# Romanised Hinglish reads naturally with an Indian English voice.
LANGUAGE_CODES = {"hinglish": "en-IN", "hi": "hi-IN", "ta": "ta-IN", "te": "te-IN", "mr": "mr-IN"}
CUSTOMER_VOICES = ("Charon", "Kore", "Puck", "Aoede", "Fenrir", "Leda")  # M F M F M F
BACKGROUND_VOICES = ("Orus", "Zephyr", "Iapetus", "Despina", "Umbriel", "Gacrux")


class Voices:
    def __init__(self, cache: Path, project: str):
        self.cache = cache
        self.cache.mkdir(parents=True, exist_ok=True)
        self.project = project
        self._creds = None

    def _headers(self) -> dict:
        if self._creds is None:
            self._creds, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )
        if not self._creds.valid:
            self._creds.refresh(google.auth.transport.requests.Request())
        return {"Authorization": f"Bearer {self._creds.token}", "x-goog-user-project": self.project}

    def speak(self, text: str, language: str, voice: str):
        """8 kHz float samples of `text` spoken by `voice` in `language` (a Kavach language)."""
        code = LANGUAGE_CODES[language]
        name = f"{code}-Chirp3-HD-{voice}"
        key = hashlib.sha256(f"{name}|{RATE}|{text}".encode()).hexdigest()[:24]
        path = self.cache / f"{key}.wav"
        if not path.exists():
            body = {
                "input": {"text": text},
                "voice": {"languageCode": code, "name": name},
                "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": RATE},
            }
            response = httpx.post(URL, json=body, headers=self._headers(), timeout=60)
            response.raise_for_status()
            path.write_bytes(base64.b64decode(response.json()["audioContent"]))
        with wave.open(io.BytesIO(path.read_bytes())) as w:
            if w.getframerate() != RATE or w.getnchannels() != 1:
                raise ValueError(f"unexpected audio format in {path}")
            return from_pcm16(w.readframes(w.getnframes()))
