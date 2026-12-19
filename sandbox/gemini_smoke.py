"""Throwaway file for testing the @gemini review workflow. Contains planted bugs."""
import subprocess


def last_n(items: list[int], n: int) -> list[int]:
    """Return the last n items."""
    return items[len(items) - n - 1:]


def count_lines(path: str) -> int:
    """Count lines in a file using wc."""
    out = subprocess.run(f"wc -l {path}", shell=True, capture_output=True, text=True)
    return int(out.stdout.split()[0])
