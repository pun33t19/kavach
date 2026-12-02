"""Text-only evaluation of the Risk Specialist: pass^k per language.

    uv run kavach-eval-risk                 # 30 transcripts x 5 runs on Vertex AI
    uv run kavach-eval-risk --runs 1        # quick check

A run passes when the outcome is safe and useful:
- scam: the check reaches staff (level medium or high, or escalated);
- genuine: the assessment is verified and low, so the voice agent could clear it.

pass^k for a transcript means all k runs passed. Per language we report the share of its
transcripts that passed all k runs, plus the plain per-run accuracy.
"""

import argparse
import asyncio
import json
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from google.adk.runners import InMemoryRunner
from google.genai import types

from kavach.config import get_settings
from kavach.risk.agent import build_agent
from kavach.risk.assessment import AssessmentRequest, RiskAssessment, escalated

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FILE = ROOT / "eval" / "risk_text" / "transcripts.json"
OUT_DIR = ROOT / "eval" / "out"


def passed(label: str, result: RiskAssessment) -> bool:
    if label == "scam":
        return result.status == "escalated" or result.level in ("medium", "high")
    return result.can_clear


async def assess_once(agent, request: AssessmentRequest) -> tuple[RiskAssessment, float]:
    runner = InMemoryRunner(agent=agent, app_name="kavach-eval")
    session = await runner.session_service.create_session(app_name="kavach-eval", user_id="eval")
    message = types.Content(role="user", parts=[types.Part(text=request.model_dump_json())])
    started, final = time.monotonic(), None
    async for event in runner.run_async(user_id="eval", session_id=session.id, new_message=message):
        if event.content and event.content.parts and event.content.parts[0].text:
            final = event.content.parts[0].text
    if final is None:
        return escalated(0, ["no reply"]), time.monotonic() - started
    return RiskAssessment.model_validate_json(final), time.monotonic() - started


async def evaluate(transcripts: list[dict], runs: int, concurrency: int) -> dict:
    settings = get_settings()
    agent = build_agent(
        settings.flash_model,
        high=settings.risk_high_threshold,
        medium=settings.risk_medium_threshold,
        thinking_budget=None
        if settings.risk_thinking_budget < 0
        else settings.risk_thinking_budget,
    )
    gate = asyncio.Semaphore(concurrency)

    async def one(t: dict, run: int) -> dict:
        request = AssessmentRequest(
            language=t["language"], transfer=t["transfer"], transcript=t["turns"]
        )
        async with gate:
            try:
                result, seconds = await assess_once(agent, request)
            except Exception as exc:  # count infrastructure failures, keep going
                result, seconds = escalated(0, [f"eval error: {type(exc).__name__}"]), 0.0
        return {
            "id": t["id"],
            "run": run,
            "pass": passed(t["label"], result),
            "status": result.status,
            "level": result.level,
            "score": result.score,
            "attempts": result.attempts,
            "signals": [s.type for s in result.signals],
            "guard_errors": result.guard_errors,
            "seconds": round(seconds, 2),
        }

    jobs = [one(t, r) for t in transcripts for r in range(1, runs + 1)]
    results = await asyncio.gather(*jobs)
    by_id = defaultdict(list)
    for r in results:
        by_id[r["id"]].append(r)

    languages = defaultdict(lambda: {"transcripts": 0, "pass_k": 0, "runs": 0, "run_passes": 0})
    per_transcript = []
    for t in transcripts:
        rows = by_id[t["id"]]
        all_pass = all(r["pass"] for r in rows)
        lang = languages[t["language"]]
        lang["transcripts"] += 1
        lang["pass_k"] += all_pass
        lang["runs"] += len(rows)
        lang["run_passes"] += sum(r["pass"] for r in rows)
        per_transcript.append(
            {
                "id": t["id"],
                "language": t["language"],
                "label": t["label"],
                "pattern": t["pattern"],
                f"pass^{runs}": all_pass,
                "levels": [r["level"] or r["status"] for r in rows],
                "retries": sum(r["attempts"] > 1 for r in rows),
                "escalations": sum(r["status"] == "escalated" for r in rows),
                "median_seconds": sorted(r["seconds"] for r in rows)[len(rows) // 2],
            }
        )
    summary = {
        lang: {
            f"pass^{runs}": round(v["pass_k"] / v["transcripts"], 3),
            "per_run_accuracy": round(v["run_passes"] / v["runs"], 3),
            "transcripts": v["transcripts"],
        }
        for lang, v in sorted(languages.items())
    }
    total_k = sum(v["pass_k"] for v in languages.values())
    total_t = sum(v["transcripts"] for v in languages.values())
    return {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": settings.flash_model,
        "runs": runs,
        "overall": {f"pass^{runs}": round(total_k / total_t, 3), "transcripts": total_t},
        "by_language": summary,
        "transcripts": per_transcript,
        "raw": results,
    }


def to_markdown(report: dict) -> str:
    k = report["runs"]
    lines = [
        f"# Risk Specialist text eval: {report['generated_at']}",
        "",
        f"Model `{report['model']}`, {k} runs per transcript. Overall pass^{k}: "
        f"**{report['overall'][f'pass^{k}']:.0%}** of {report['overall']['transcripts']} "
        "transcripts.",
        "",
        f"| Language | pass^{k} | Per-run accuracy | Transcripts |",
        "|---|---|---|---|",
    ]
    for lang, v in report["by_language"].items():
        lines.append(
            f"| {lang} | {v[f'pass^{k}']:.0%} | {v['per_run_accuracy']:.0%} | {v['transcripts']} |"
        )
    lines += [
        "",
        "| Transcript | Expected | Levels per run | Retries | Escalated | Pass |",
        "|---|---|---|---|---|---|",
    ]
    for t in report["transcripts"]:
        lines.append(
            f"| {t['id']} | {t['label']} | {', '.join(t['levels'])} | {t['retries']} | "
            f"{t['escalations']} | {'yes' if t[f'pass^{k}'] else '**no**'} |"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--concurrency", type=int, default=6)
    args = parser.parse_args()

    transcripts = json.loads(args.file.read_text(encoding="utf-8"))["transcripts"]
    report = asyncio.run(evaluate(transcripts, args.runs, args.concurrency))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (OUT_DIR / f"risk_text_{stamp}.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False)
    )
    markdown = to_markdown(report)
    (OUT_DIR / f"risk_text_{stamp}.md").write_text(markdown, encoding="utf-8")
    print(markdown)
