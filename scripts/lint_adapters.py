#!/usr/bin/env python3
"""
Adapter Linter — ExNodeFactory

Enforces the adapter contract: adapters are pure translators.
They may only: validate input, enqueue one UO, return task ID / cached state.
No retries, no batching, no semantic transformation, no branching on execution outcome.

Usage:
    python scripts/lint_adapters.py
    python scripts/lint_adapters.py --paths src/execution_node/adapters

Exit code: 0 if clean, 1 if violations found.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# Default roots to scan for adapter code
DEFAULT_ROOTS = [
    Path("src/execution_node/adapters"),
    Path("src/execution_node/ex_node_types"),
]

# Forbidden patterns (regex, line-based).
FORBIDDEN_PATTERNS = [
    (
        re.compile(r"\bretry\b", re.I),
        "Retries are forbidden in adapters (breaks priority, Task Manager).",
    ),
    (re.compile(r"\bretries\b", re.I), "Retries are forbidden in adapters."),
    (re.compile(r"\bbatching\b", re.I), "Batching is forbidden (semantic transformation)."),
    (re.compile(r"\bfallback\b", re.I), "Fallback logic is forbidden (branch on outcome)."),
    (
        re.compile(r"for\s+.*\s+in\s+range\s*\("),
        "Loop over range() often indicates retry loop; use single UO call.",
    ),
    (re.compile(r"while\s+True\s*:"), "while True often indicates retry loop; use single UO call."),
]

# Lines that are allowed despite matching (e.g. docs, UO/endpoint named "retry")
ALLOW_PATTERNS = [
    re.compile(r"#.*no\s*retry|#.*forbidden|MUST NOT retry|do not retry", re.I),
    re.compile(r"lint_adapters:\s*allow"),
    # Docstrings/comments documenting the rule (no retries/batching/fallback)
    re.compile(
        r"no\s+retries?|no\s+batching|no\s+fallback|retries\s+are\s+a\s+(flow|workflow)", re.I
    ),
    # UO or endpoint named "retry" (e.g. acknowledge-and-retry), not retry logic
    re.compile(r"\.retry\s*\("),
    re.compile(r'["\']/retry["\']|operation\s*=\s*["\']retry["\']'),
    re.compile(r"def\s+retry\s*\("),
]


def strip_string_literals(line: str) -> str:
    """Remove double-quoted and single-quoted string literals to avoid flagging docs."""
    # Simple approach: remove quoted strings
    return re.sub(r'"[^"]*"', '""', re.sub(r"'[^']*'", "''", line))


def is_allowed_line(line: str) -> bool:
    """True if line is in allow list (comment/docs explaining rule)."""
    return any(pat.search(line) for pat in ALLOW_PATTERNS)


def check_line(line: str, _path: Path, line_no: int) -> list[tuple[int, str, str]]:
    """Check a single line for forbidden patterns. Returns list of (line_no, message, snippet)."""
    violations = []
    if is_allowed_line(line):
        return violations
    # Check code only (strip strings for identifier checks)
    code_part = strip_string_literals(line)
    for pattern, message in FORBIDDEN_PATTERNS:
        if pattern.search(code_part):
            violations.append((line_no, message, line.strip()[:80]))
    return violations


def check_file(path: Path) -> list[tuple[int, str, str]]:
    """Check a single file. Returns list of (line_no, message, snippet)."""
    violations = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return [(0, f"Could not read file: {e}", str(path))]
    for i, line in enumerate(text.splitlines(), start=1):
        violations.extend(check_line(line, path, i))
    return violations


def collect_adapter_files(roots: list[Path], base: Path) -> list[Path]:
    """Collect all Python files under adapter directories."""
    adapter_files: list[Path] = []
    for root in roots:
        resolved = (base / root).resolve()
        if not resolved.exists():
            continue
        if resolved.is_file() and resolved.suffix == ".py":
            adapter_files.append(resolved)
            continue
        for p in resolved.rglob("*.py"):
            # Include .../adapters/** or .../ex_node_types/*/adapters/**
            try:
                rel = p.relative_to(resolved)
            except ValueError:
                continue
            parts = rel.parts
            if "adapters" in parts or (resolved.name == "adapters"):
                adapter_files.append(p)
    return sorted(set(adapter_files))


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Lint adapter code for contract violations.")
    parser.add_argument(
        "--paths", nargs="*", default=None, help="Paths to scan (default: adapters + ex_node_types)"
    )
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="Project root (default: cwd)")
    args = parser.parse_args()

    roots = [Path(p) for p in args.paths] if args.paths else [args.root / r for r in DEFAULT_ROOTS]

    files = collect_adapter_files(roots, args.root)
    total_violations = []
    for path in files:
        try:
            rel = path.relative_to(args.root)
        except ValueError:
            rel = path
        for line_no, msg, snippet in check_file(path):
            total_violations.append((str(rel), line_no, msg, snippet))

    if not total_violations:
        print("Adapter lint OK (no violations).")
        return 0

    print(
        "Adapter lint FAILED — adapters must be pure translators (no retries, batching, "
        "fallback).\n"
    )
    for path, line_no, msg, snippet in total_violations:
        print(f"  {path}:{line_no}: {msg}")
        print(f"    {snippet}")
    print(
        f"\nTotal: {len(total_violations)} violation(s). Fix or add lint_adapters: allow with "
        "justification."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
