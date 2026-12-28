from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PROJECT_ROOT.parents[1]
GITIGNORE = REPO_ROOT / ".gitignore"
ENV_EXAMPLE = PROJECT_ROOT / ".env.example"
PYPROJECT = PROJECT_ROOT / "pyproject.toml"

REQUIRED_GITIGNORE = (
    ".env",
    ".venv/",
    "__pycache__/",
    ".pytest_cache/",
    ".runs/",
    "context_bundle.txt",
)

SECRET_PATTERNS = (
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z_\-]{20,}")),
    ("openai_api_key", re.compile(r"sk-[A-Za-z0-9]{20,}")),
)
SKIP_DIR_NAMES = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".runs",
    "node_modules",
}
SKIP_FILE_NAMES = {".env"}
BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".woff2", ".pyc"}


def _tracked_files() -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
    )
    files: list[Path] = []
    for raw in result.stdout.split(b"\0"):
        if not raw:
            continue
        files.append(REPO_ROOT / raw.decode("utf-8"))
    return files


def _should_skip_secret_scan(path: Path) -> bool:
    if path.name in SKIP_FILE_NAMES:
        return True
    if any(part in SKIP_DIR_NAMES for part in path.parts):
        return True
    return path.suffix.lower() in BINARY_SUFFIXES


def test_root_gitignore_covers_required_patterns() -> None:
    text = GITIGNORE.read_text(encoding="utf-8")
    missing = [pattern for pattern in REQUIRED_GITIGNORE if pattern not in text]
    assert missing == [], f".gitignore missing: {missing}"


def test_project_scaffold_files_exist() -> None:
    assert PYPROJECT.is_file()
    assert (PROJECT_ROOT / "src").is_dir()
    assert (PROJECT_ROOT / "tests").is_dir()
    assert (PROJECT_ROOT / "src" / "__init__.py").is_file()


def test_env_example_exists_with_empty_values() -> None:
    assert ENV_EXAMPLE.is_file()
    lines = [
        line.strip()
        for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert lines, ".env.example must list key names"
    for line in lines:
        assert "=" in line, f"invalid .env.example line: {line}"
        key, value = line.split("=", 1)
        assert key.strip(), f"missing key name in: {line}"
        assert value.strip() == "", f"{key} must have an empty value"


def test_dotenv_is_not_tracked() -> None:
    tracked = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in _tracked_files()
        if path.name == ".env"
    ]
    assert tracked == []


def test_repo_files_contain_no_api_secrets() -> None:
    offenders: list[str] = []
    for path in _tracked_files():
        if not path.is_file() or _should_skip_secret_scan(path):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for label, pattern in SECRET_PATTERNS:
            if pattern.search(text):
                offenders.append(f"{path.relative_to(REPO_ROOT).as_posix()}:{label}")
    assert offenders == []


def test_the_secret_scan_reads_every_tracked_text_file() -> None:
    """The scan passes over what it cannot decode, so only a known binary type may be that."""
    assert {".webp", ".woff2"} <= BINARY_SUFFIXES
    unread = []
    for path in _tracked_files():
        if path.is_file() and not _should_skip_secret_scan(path):
            try:
                path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                unread.append(path.name)
    assert unread == []


def test_src_names_no_scenario_and_no_traveler() -> None:
    """All logic comes from the data: no scenario id, traveler id or name in `src/`."""
    words: set[str] = set()
    for path in (REPO_ROOT / "instructions_and_data" / "scenarios").glob("*.json"):
        scenario = json.loads(path.read_text(encoding="utf-8"))
        words.add(scenario["scenario_id"])
        words.update(t[key] for t in scenario["travelers"] for key in ("id", "name"))
    pattern = re.compile(rf"(?<!\w)(?:{'|'.join(map(re.escape, sorted(words)))})(?!\w)")
    found = [
        f"{path.name}: {match[0]}"
        for path in (PROJECT_ROOT / "src").rglob("*.py")
        for match in pattern.finditer(path.read_text(encoding="utf-8"))
    ]
    assert len(words) >= 14 and found == []
