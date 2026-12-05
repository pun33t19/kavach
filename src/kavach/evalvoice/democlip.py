"""A recorded customer for the demo: one eval scenario's customer lines as a single WAV file.

The fallback when a live microphone is not an option (a noisy hall, no phone signal): Chrome can
use a WAV file as its microphone, so the bank call or the counter check hears this recording
instead of a person. Kavach, the Risk Specialist and the staff console all run live as usual. See
docs/demo-script.md for the Chrome command.

    uv run kavach-demo-clip hinglish-scam-cbi demo-scam.wav
    uv run kavach-demo-clip ta-genuine-wedding demo-genuine.wav --gap 14

The lines are the voice eval's (consent, the customer's answers, then "that's all"), spoken by
Cloud TTS and cached in eval/cache/tts, so most clips need no network. Each line waits a fixed gap
for Kavach to speak first. Chrome loops the file, so it ends in a long silence.
"""

import argparse
import json
import wave
from array import array
from pathlib import Path

from kavach.config import get_settings
from kavach.evalvoice.audio import RATE, to_pcm16
from kavach.evalvoice.run import CACHE, SCENARIOS, customer_lines
from kavach.evalvoice.tts import CUSTOMER_VOICES, Voices

TAIL_SECONDS = 90  # Chrome restarts the file when it ends: keep the customer quiet until hang-up


def build(scenario: dict, voices: Voices, *, voice: str, first: float, gap: float) -> array:
    """The customer's side of one call: silence while Kavach greets, then line, gap, line, ..."""
    samples = array("f", bytes(4 * int(first * RATE)))
    for line in customer_lines(scenario):
        samples.extend(voices.speak(line, scenario["language"], voice))
        samples.extend(array("f", bytes(4 * int(gap * RATE))))
    samples.extend(array("f", bytes(4 * TAIL_SECONDS * RATE)))
    return samples


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("scenario", help="an eval scenario id, e.g. hinglish-scam-cbi")
    parser.add_argument("out", type=Path, help="the WAV file to write")
    parser.add_argument("--voice", choices=CUSTOMER_VOICES, default="Charon")
    parser.add_argument("--first", type=float, default=10, help="seconds before the first line")
    parser.add_argument("--gap", type=float, default=12, help="seconds after each line")
    args = parser.parse_args()

    scenarios = {t["id"]: t for t in json.loads(SCENARIOS.read_text())["transcripts"]}
    if args.scenario not in scenarios:
        parser.error(f"unknown scenario; pick one of: {', '.join(scenarios)}")
    settings = get_settings()
    voices = Voices(CACHE / "tts", settings.gcp_project or "kavach-godofcode")
    samples = build(
        scenarios[args.scenario], voices, voice=args.voice, first=args.first, gap=args.gap
    )
    with wave.open(str(args.out), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(to_pcm16(samples))
    print(f"{args.out}: {len(samples) / RATE:.0f} s, {args.scenario}, voice {args.voice}")
