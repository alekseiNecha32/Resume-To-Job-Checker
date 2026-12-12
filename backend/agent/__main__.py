"""Run the agent from the backend folder:

    python -m agent
    python -m agent --resume my_resume.txt --job my_job.txt
    python -m agent --with-score     (also gives it the app's ML match score tool)
"""
import argparse
import os
import sys
from pathlib import Path

from dotenv import dotenv_values
from openai import OpenAI

from agent.harness import run_agent
from agent.trace import Trace

AGENT_FOLDER = Path(__file__).resolve().parent
SAMPLES = AGENT_FOLDER / "samples"
MAX_CHARS = 20_000


def make_client():
    # Read only the OpenAI key, so the agent never loads the Stripe or Supabase keys.
    env_file = dotenv_values(AGENT_FOLDER.parent / ".env")
    key = os.getenv("OPENAI_API_KEY") or env_file.get("OPENAI_API_KEY")
    if not key:
        sys.exit("OPENAI_API_KEY is not set. Add it to backend/.env.")
    return OpenAI(api_key=key, timeout=60)


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8")[:MAX_CHARS]
    except (OSError, UnicodeDecodeError) as error:
        sys.exit(f"Could not read {path} as a text file: {error}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="python -m agent", description="Tailor a resume to a job.")
    parser.add_argument("--resume", default=SAMPLES / "resume.txt", help="resume text file")
    parser.add_argument("--job", default=SAMPLES / "job.txt", help="job description text file")
    parser.add_argument("--with-score", action="store_true", help="use the app's ML match score")
    args = parser.parse_args()
    resume, job = read_text(args.resume), read_text(args.job)

    score_fn = None
    if args.with_score:
        # Stops a harmless scikit-learn warning on Windows about counting CPU cores.
        os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(os.cpu_count() or 1))
        from agent.scoring import ml_score
        score_fn = ml_score

    trace = Trace()
    print("Working...")
    result = run_agent(make_client(), resume, job, trace, score_fn=score_fn)

    for number, suggestion in enumerate(result.suggestions, start=1):
        print(f"\nSuggestion {number}")
        print(f"  Before: {suggestion['original']}")
        print(f"  After:  {suggestion['new']}")
        print(f"  Why:    {suggestion['reason']}")

    print(f"\n{result.answer}")
    if result.score_before is not None:
        print(f"\nMatch score: {result.score_before} -> {result.score_after}")
    print(
        f"\nStatus: {result.status} | Steps: {result.steps} | Tokens: {result.tokens} "
        f"| Rejected by guardrail: {result.rejected}"
    )
    print(f"Trace: {trace.path}")


if __name__ == "__main__":
    main()
