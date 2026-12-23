"""Stage 1 baseline: one naive agent, no tools, 3 runs for each of s2 and s3.

Completed runs are never overwritten, so a rerun only fills in missing ones.
"""
import datetime as dt
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DATA = REPO / "instructions_and_data"
RUNS = REPO / "your_solution" / "stage1-single-agent" / "runs"
TEMPLATE = HERE / "prompts" / "stage1_single.txt"

MODEL = "gemini-3.8-flash"
THINKING_LEVEL = "medium"
SCENARIOS = ("s2", "s3")
RUNS_PER_SCENARIO = 3
TIMEOUT_MS = 180_000
BACKOFF_SEC = (30, 60, 120)
PAUSE_SEC = 5
RETRY_CODES = {429, 500, 502, 503, 504}
DAILY_QUOTA = re.compile(r"per\s?day|daily|quota_exceeded", re.I)

PLACEHOLDERS = {
    "scenario_json": None,
    "rules_json": DATA / "data" / "rules.json",
    "transport_json": DATA / "data" / "transport.json",
    "hotels_json": DATA / "data" / "hotels.json",
    "activities_json": DATA / "data" / "activities.json",
    "schema_json": DATA / "output-format" / "trip_plan.schema.json",
}


class DailyQuotaError(RuntimeError):
    pass


def scrub(text, key=""):
    """Removes secrets and local paths before anything is written to the public repo."""
    if key:
        text = text.replace(key, "<api-key>")
    text = re.sub(r"key=[^&\s\"']+", "key=<redacted>", text)
    text = re.sub(r"AIza[0-9A-Za-z_\-]{10,}", "<api-key>", text)
    for path, label in ((REPO, "<repo>"), (Path.home(), "<home>")):
        for variant in (str(path).replace("\\", "\\\\"), str(path), path.as_posix()):
            text = text.replace(variant, label)
    return text


def write(path, content):
    if not isinstance(content, str):
        content = json.dumps(content, ensure_ascii=False, indent=2)
    path.write_text(content, encoding="utf-8", newline="")


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def render(sid):
    prompt = TEMPLATE.read_text(encoding="utf-8")
    for name, path in PLACEHOLDERS.items():
        path = path or DATA / "scenarios" / f"{sid}.json"
        prompt = prompt.replace("{" + name + "}", path.read_text(encoding="utf-8").strip())
    return prompt


def extract_plan(raw):
    """Strips markdown fences only. Returns (json_text, plan) or (json_text, None)."""
    text = raw.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.S)
    if fenced:
        text = fenced.group(1)
    try:
        plan = json.loads(text)
    except json.JSONDecodeError:
        return text, None
    return text, plan if isinstance(plan, dict) else None


def validate(run_dir, sid):
    """Runs the official checker on an isolated folder and reads this scenario's block."""
    proc = subprocess.run(
        [sys.executable, "-B", str(DATA / "selfValidationTool" / "validate.py"), str(run_dir)],
        capture_output=True, encoding="utf-8", errors="replace",
        env={**os.environ, "PYTHONUTF8": "1"},
    )
    write(run_dir / "validation.txt", scrub(f"{proc.stdout}\n--- stderr ---\n{proc.stderr}"))
    block = re.search(rf"\({sid}\) ===\n(.*?)(?=\n===|\n\n|\Z)", proc.stdout, re.S)
    lines = block.group(1).splitlines() if block else []
    fails = [ln.strip()[2:] for ln in lines if ln.strip().startswith("✗")]
    return {
        # fail closed: no readable result block for this scenario is not a pass
        "validator_crashed": "Traceback" in proc.stderr or not block,
        "validator_fails": [f for f in fails if not f.startswith("trace: חסר הקובץ")],
    }


def evaluate(run_dir, sid, raw):
    """Turns a raw model answer into the verdict for one run."""
    text, plan = extract_plan(raw)
    if plan is None:
        return {"status": None, "invalid_json": True, "false_infeasible": False,
                "validator_crashed": False, "validator_fails": [], "hard_pass": False}
    write(run_dir / f"trip_plan_{sid}.json", text)
    result = {"status": plan.get("status"), "invalid_json": False,
              "false_infeasible": plan.get("status") == "infeasible", **validate(run_dir, sid)}
    result["hard_pass"] = not (result["false_infeasible"] or result["validator_crashed"]
                               or result["validator_fails"])
    return result


def call(client, prompt, config, run_dir, key):
    """One model call. Retries infrastructure errors only, never a bad answer."""
    attempts = []
    for wait in (*BACKOFF_SEC, None):
        started = time.monotonic()
        try:
            response = client.models.generate_content(model=MODEL, contents=prompt, config=config)
            return response, round(time.monotonic() - started, 1), attempts
        except errors.APIError as exc:
            body = scrub(f"{exc.code} {exc}", key)
            attempts.append({"at": dt.datetime.now(dt.timezone.utc).isoformat(), "error": body})
            write(run_dir / "infra_errors.json", attempts)
            if exc.code not in RETRY_CODES:
                raise RuntimeError(body) from None
            if exc.code == 429 and DAILY_QUOTA.search(body):
                raise DailyQuotaError(body) from None
        except httpx.TransportError as exc:
            attempts.append({"at": dt.datetime.now(dt.timezone.utc).isoformat(),
                             "error": scrub(repr(exc), key)})
            write(run_dir / "infra_errors.json", attempts)
        if wait is None:
            raise RuntimeError(f"gave up after {len(attempts)} infrastructure errors: "
                               f"{attempts[-1]['error']}")
        print(f"  infrastructure error, waiting {wait}s")
        time.sleep(wait)


def summarize():
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(RUNS.glob("*/result.json"))]
    write(RUNS / "summary.json", {
        "runs": len(rows),
        "hard_pass": sum(r["hard_pass"] for r in rows),
        "results": rows,
    })


def main():
    load_dotenv(HERE / ".env")
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        sys.exit("GEMINI_API_KEY is missing. Add it to yourProjectCode/.env")
    client = genai.Client(api_key=key, http_options=types.HttpOptions(
        timeout=TIMEOUT_MS, retry_options=types.HttpRetryOptions(attempts=1)))
    try:
        max_output = client.models.get(model=MODEL).output_token_limit
    except errors.APIError as exc:
        sys.exit(scrub(f"model check failed: {exc}", key))
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        max_output_tokens=max_output,
        thinking_config=types.ThinkingConfig(thinking_level=THINKING_LEVEL),
    )
    template_sha = sha256(TEMPLATE.read_text(encoding="utf-8"))
    for sid in SCENARIOS:
        prompt = render(sid)
        for n in range(1, RUNS_PER_SCENARIO + 1):
            run_dir = RUNS / f"{sid}_run{n}"
            if (run_dir / "result.json").exists():
                print(f"{sid} run {n}: already done, kept")
                continue
            run_dir.mkdir(parents=True, exist_ok=True)
            print(f"{sid} run {n}: calling {MODEL}")
            response, latency, infra = call(client, prompt, config, run_dir, key)
            raw = response.text or ""
            write(run_dir / "raw.txt", raw)
            dump = response.model_dump(mode="json", exclude_none=True,
                                       exclude={"sdk_http_response"})
            for candidate in dump.get("candidates", []):
                for part in candidate.get("content", {}).get("parts", []):
                    part.pop("thought_signature", None)
            write(run_dir / "response.json", scrub(json.dumps(dump, ensure_ascii=False, indent=2), key))
            usage = response.usage_metadata
            finish = response.candidates[0].finish_reason if response.candidates else None
            write(run_dir / "settings.json", {
                "model": MODEL,
                "model_version": response.model_version,
                "api": "generate_content",
                "response_mime_type": "application/json",
                "response_schema": None,
                "tools": None,
                "thinking_level": THINKING_LEVEL,
                "max_output_tokens": max_output,
                "temperature": None,
                "temperature_note": "not sent: model default is used",
                "timeout_ms": TIMEOUT_MS,
                "sdk_attempts": 1,
                "finish_reason": finish.value if finish else None,
                "prompt_tokens": usage.prompt_token_count if usage else None,
                "output_tokens": usage.candidates_token_count if usage else None,
                "thoughts_tokens": usage.thoughts_token_count if usage else None,
                "latency_sec": latency,
                "infra_errors": len(infra),
                "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "google_genai_version": genai.__version__,
                "python_version": platform.python_version(),
                "template_sha256": template_sha,
                "rendered_prompt_sha256": sha256(prompt),
            })
            result = {"run": f"{sid}_run{n}", **evaluate(run_dir, sid, raw)}
            write(run_dir / "result.json", result)
            summarize()
            print(f"  status={result['status']} hard_pass={result['hard_pass']} "
                  f"fails={len(result['validator_fails'])} latency={latency}s")
            time.sleep(PAUSE_SEC)
    summarize()


if __name__ == "__main__":
    try:
        main()
    except DailyQuotaError as exc:
        sys.exit(f"daily quota reached, stopping: {exc}")
