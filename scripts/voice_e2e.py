"""End-to-end voice check against a running app, with synthetic speech (macOS only).

    uv run python scripts/voice_e2e.py --base http://localhost:8090 --scenario hinglish-scam
    uv run python scripts/voice_e2e.py --base http://localhost:8090 --scenario tamil-genuine

It registers a phone for the scenario's customer (reading the code from the staff SMS inbox),
closes the customer's FD (a flagged transfer), answers the bank call, then streams the customer's
spoken answers into /api/voice/{call_id}: each answer is spoken by a macOS voice (`say`) and
converted to 16 kHz PCM (`afconvert`). Kavach's audio is discarded; its transcripts, the
assessments and the outcome are printed. Needs KAVACH_DEMO_STAFF_PASSWORD in the environment
(or .env), and the Risk Specialist running.
"""

import argparse
import asyncio
import json
import os
import re
import subprocess
import tempfile
import time
import wave
from pathlib import Path

import httpx
import websockets

SCENARIOS = {
    "hinglish-scam": {
        "customer": "C001",
        "fd": "FD001-1",
        "voice": "Lekha",
        "expect": "escalated",
        "answers": [
            "हाँ, ठीक है, पूछिए।",
            "मुझे सीबीआई अफसर का फोन आया था, बोले मेरे आधार से मनी लॉन्ड्रिंग हुई है, इसलिए पैसे "
            "जाँच वाले खाते में भेजने हैं।",
            "उन्हीं अफसर ने कहा था, वो अभी भी वीडियो कॉल पर हैं और बोले किसी को मत बताना।",
            "हाँ, वो अभी भी लाइन पर हैं।",
        ],
    },
    "tamil-genuine": {
        "customer": "C002",
        "fd": "FD002-1",
        "voice": "Vani",
        "expect": "clear_pending_ack",
        "answers": [
            "ஆம், சரி, கேளுங்கள்.",
            "என் பேத்தியின் திருமணத்திற்கு நகை வாங்க வேண்டும்.",
            "நானே முடிவு செய்தேன், என் மகள் என்னுடன் இருக்கிறாள்.",
            "இல்லை, யாரும் அழைப்பில் இல்லை, எல்லோருக்கும் தெரியும்.",
        ],
    },
}
CHUNK = 3200  # 100 ms of 16 kHz PCM16


def speak(text: str, voice: str, folder: Path, index: int) -> bytes:
    aiff, wav = folder / f"{index}.aiff", folder / f"{index}.wav"
    subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True)  # noqa: S603,S607
    subprocess.run(  # noqa: S603
        ["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(wav)],  # noqa: S607
        check=True,
    )
    with wave.open(str(wav)) as w:
        return w.readframes(w.getnframes())


def password() -> str:
    if os.environ.get("KAVACH_DEMO_STAFF_PASSWORD"):
        return os.environ["KAVACH_DEMO_STAFF_PASSWORD"]
    for line in Path(".env").read_text().splitlines():
        if line.startswith("KAVACH_DEMO_STAFF_PASSWORD="):
            return line.split("=", 1)[1]
    raise SystemExit("Set KAVACH_DEMO_STAFF_PASSWORD")


def setup(base: str, scenario: dict) -> tuple[str, str]:
    """Register a phone, close the FD (which rings it), answer. Returns (call_id, cookie)."""
    staff = httpx.Client(base_url=base, timeout=30)
    staff.post("/api/staff/login", json={"username": "fraudops", "password": password()})
    phone = httpx.Client(base_url=base, timeout=60)
    customer = scenario["customer"]
    phone.post("/api/devices/start", json={"customer_id": customer}).raise_for_status()
    sms = next(s for s in staff.get("/api/demo/sms").json() if s["customer_id"] == customer)
    code = re.search(r"\b(\d{6})\b", sms["body"]).group(1)
    phone.post(
        "/api/devices/verify", json={"customer_id": customer, "code": code}
    ).raise_for_status()
    transfer = phone.post(
        "/api/transfers",
        json={
            "customer_id": customer,
            "entry_point": "app",
            "kind": "fd_closure",
            "fd_id": scenario["fd"],
        },
    ).json()
    assert transfer["state"] == "cooling_off", transfer  # noqa: S101
    call_id = transfer["call_id"]
    phone.post(f"/api/calls/{call_id}/answer", json={"answer": "answer"}).raise_for_status()
    return call_id, phone.cookies["kavach_device"]


async def run(base: str, name: str) -> str:
    scenario = SCENARIOS[name]
    call_id, cookie = setup(base, scenario)
    folder = Path(tempfile.mkdtemp(prefix="kavach-voice-"))
    clips = [speak(t, scenario["voice"], folder, i) for i, t in enumerate(scenario["answers"])]
    url = base.replace("http", "ws", 1) + f"/api/voice/{call_id}"
    outcome, started = None, time.monotonic()
    async with websockets.connect(
        url, additional_headers={"Cookie": f"kavach_device={cookie}"}, max_size=None
    ) as ws:
        turn_done = asyncio.Event()
        playback = {"until": 0.0}  # when Kavach's audio would finish playing on a real phone

        async def listen():
            nonlocal outcome
            async for message in ws:
                if isinstance(message, bytes):
                    now = time.monotonic()
                    seconds = len(message) / 2 / 24000  # 24 kHz, 16-bit mono
                    playback["until"] = max(playback["until"], now) + seconds
                    continue
                data = json.loads(message)
                t = f"{time.monotonic() - started:5.1f}s"
                if data["type"] == "transcript" and data["final"]:
                    print(
                        t,
                        "CUSTOMER:" if data["speaker"] == "customer" else "KAVACH:  ",
                        data["text"],
                    )
                elif data["type"] == "turn_complete":
                    turn_done.set()
                elif data["type"] in ("assessment", "outcome", "control", "ended"):
                    print(t, data)
                    if data["type"] in ("outcome", "ended"):
                        outcome = data.get("outcome", outcome)

        listener = asyncio.create_task(listen())
        silence = b"\x00" * CHUNK
        for clip in clips:
            await asyncio.wait_for(turn_done.wait(), 60)
            turn_done.clear()
            # A real customer waits until Kavach has finished speaking before answering.
            await asyncio.sleep(max(0.0, playback["until"] - time.monotonic()) + 0.5)
            if listener.done():
                break
            for i in range(0, len(clip), CHUNK):
                await ws.send(clip[i : i + CHUNK])
                await asyncio.sleep(0.1)
            for _ in range(15):  # 1.5 s of silence: end of the customer's turn
                await ws.send(silence)
                await asyncio.sleep(0.1)
        try:
            await asyncio.wait_for(listener, 90)
        except TimeoutError:
            await ws.send(json.dumps({"type": "hangup"}))
    print(f"\nscenario {name}: outcome={outcome} expected={scenario['expect']}")
    return outcome


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:8090")
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), default="hinglish-scam")
    args = parser.parse_args()
    asyncio.run(run(args.base, args.scenario))


if __name__ == "__main__":
    main()
