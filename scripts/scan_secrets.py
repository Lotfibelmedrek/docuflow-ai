"""Fail CI when tracked files contain obvious credentials.

This is a small, dependency-free safety net for the repository. It scans
git-tracked text files for high-confidence secret patterns and refuses to
run when a local `.env` file is tracked.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path


PATTERNS = {
    "private key block": re.compile(
        r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"
    ),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "OpenAI/OpenRouter key": re.compile(
        r"\bsk-(?:or-|proj-)?[A-Za-z0-9_-]{20,}\b"
    ),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    "Slack token": re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "SendGrid key": re.compile(r"\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\b"),
}

ALLOWED_NAMES = {".env.example"}
SKIPPED_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".pdf",
    ".webp",
    ".ico",
    ".woff",
    ".woff2",
    ".lock",
}


def tracked_files() -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        check=True,
        capture_output=True,
    )
    return [
        Path(raw.decode("utf-8"))
        for raw in result.stdout.split(b"\0")
        if raw
    ]


def scan() -> list[str]:
    problems: list[str] = []
    files = tracked_files()

    for path in files:
        if path.name == ".env":
            problems.append(f"{path}: environment file must not be tracked")
            continue

        if path.name in ALLOWED_NAMES or path.suffix.lower() in SKIPPED_SUFFIXES:
            continue

        try:
            content = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue

        for label, pattern in PATTERNS.items():
            for match in pattern.finditer(content):
                line = content.count("\n", 0, match.start()) + 1
                problems.append(f"{path}:{line}: possible {label}")

    return problems


def main() -> int:
    problems = scan()

    if problems:
        print("Potential secrets detected:")

        for problem in problems:
            print(f"  {problem}")

        return 1

    print("Secret scan clean.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
