#!/usr/bin/env python3
"""Deterministic glue around a tool-less Gemini PR review.

Design: the model never touches GitHub. It only reads files this script wrote
(`prepare`) and prints one JSON object; this script validates that object and
posts it (`post`). So a prompt-injected diff can, at worst, produce bad review
text: it cannot pick the target PR, the review event, or call any API.

Subcommands (all config via env vars, never argv, so values can't leak into
process listings or be shell-interpolated by the workflow):

  prepare  GITHUB_TOKEN REPOSITORY PR_NUMBER [EXCLUDED_PATHS] [--out DIR]
  post     GITHUB_TOKEN REPOSITORY PR_NUMBER HEAD_SHA GEMINI_OUTPUT
           [EXCLUDED_PATHS] [RUN_URL] [--dir DIR] [--dry-run]

Stdlib only, Python 3.10+. Repo-agnostic: repo-specific values arrive via env.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_DIR = ".gemini/review"
MAX_DIFF_BYTES = 150_000  # keeps the prompt well inside the model context
MAX_BODY_CHARS = 8_000  # PR body shown to the model (untrusted data)
MAX_COMMENTS = 25
MAX_COMMENT_CHARS = 4_000
MAX_SUMMARY_CHARS = 8_000
MAX_REVIEW_BODY_CHARS = 60_000  # GitHub rejects review bodies > 65536
ZWSP = "\u200b"

# path -> side ("LEFT"/"RIGHT") -> {line number: hunk index}
ValidLines = dict[str, dict[str, dict[int, int]]]


# --------------------------------------------------------------------------- #
# GitHub REST client (single choke point so tests can replace it)
# --------------------------------------------------------------------------- #
class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


class GitHubClient:
    def __init__(self, token: str, api_url: str = "https://api.github.com") -> None:
        self._token = token
        self._api_url = api_url.rstrip("/")

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            self._api_url + path,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "gemini-review-script",
                **({"Content-Type": "application/json"} if data else {}),
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (https only)
                return json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as exc:
            # Never include request headers; the response body is GitHub's own error JSON.
            raise ApiError(exc.code, exc.read().decode("utf-8", "replace")[:500]) from None


# --------------------------------------------------------------------------- #
# Input validation (edges)
# --------------------------------------------------------------------------- #
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def require_env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise SystemExit(f"error: environment variable {name} is required")
    return value


def validate_repo(repo: str) -> str:
    if not _REPO_RE.match(repo):
        raise SystemExit("error: REPOSITORY must look like owner/name")
    return repo


def validate_pr_number(raw: str) -> int:
    if not raw.isdigit() or int(raw) < 1:
        raise SystemExit("error: PR_NUMBER must be a positive integer")
    return int(raw)


def validate_sha(sha: str) -> str:
    # head_sha goes into $GITHUB_OUTPUT and an API payload: insist on pure hex.
    if not _SHA_RE.match(sha):
        raise SystemExit("error: HEAD_SHA must be a 40-char lowercase hex sha")
    return sha


def parse_excluded(raw: str) -> list[str]:
    """Space-separated path prefixes -> normalised directory/file prefixes."""
    out: list[str] = []
    for p in raw.split():
        p = p.removeprefix("./").rstrip("/")  # NOT lstrip: it would eat ".github" -> "github"
        if p:
            out.append(p)
    return out


def is_excluded(path: str, excluded: list[str]) -> bool:
    # Match whole path segments so "docs" excludes "docs/x" but not "docs-extra/x".
    return any(path == e or path.startswith(e + "/") for e in excluded)


# --------------------------------------------------------------------------- #
# Diff parsing / annotation
# --------------------------------------------------------------------------- #
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


@dataclass
class Row:
    kind: str  # "+", "-" or " "
    old: int | None
    new: int | None
    text: str
    hunk: int


def parse_patch(patch: str) -> list[Row]:
    """Parse one file's unified-diff `patch` into rows with real line numbers.

    The model is handed these numbers instead of counting hunk offsets itself;
    LLMs miscount, and a wrong line makes the review POST fail with 422.
    """
    rows: list[Row] = []
    old = new = 0
    hunk = -1
    for line in patch.split("\n"):
        m = _HUNK_RE.match(line)
        if m:
            hunk += 1
            old, new = int(m.group(1)), int(m.group(2))
            continue
        if hunk < 0 or not line or line.startswith("\\"):  # "\ No newline at end of file"
            continue
        kind, text = line[0], line[1:]
        if kind == "+":
            rows.append(Row("+", None, new, text, hunk))
            new += 1
        elif kind == "-":
            rows.append(Row("-", old, None, text, hunk))
            old += 1
        elif kind == " ":
            rows.append(Row(" ", old, new, text, hunk))
            old += 1
            new += 1
    return rows


def format_row(row: Row) -> str:
    left = "-" if row.old is None else str(row.old)
    right = "-" if row.new is None else str(row.new)
    return f"L{left:>5} R{right:>5} | {row.kind}{row.text}"


def build_diff(
    files: list[dict[str, Any]], excluded: list[str], max_bytes: int = MAX_DIFF_BYTES
) -> tuple[str, ValidLines, list[str]]:
    """Render annotated diff text + the set of commentable lines.

    Returns (diff_text, valid_lines, reviewed_paths). Only lines actually
    emitted into the text are registered as valid, so truncation can't let the
    model comment on something it never saw.

    Strictness: RIGHT = added and context lines; LEFT = removed lines only.
    """
    out: list[str] = []
    valid: ValidLines = {}
    reviewed: list[str] = []
    notes: list[str] = []
    size = 0
    truncated = False

    for f in files:
        path = str(f.get("filename", ""))
        if not path:
            continue
        if is_excluded(path, excluded):
            continue
        patch = f.get("patch")
        if not patch:  # binary, mode-only change, or too large for the API to inline
            notes.append(f"### SKIPPED: {path} (no textual patch: binary, empty or too large)")
            continue
        if truncated:
            notes.append(f"### SKIPPED: {path} (diff size cap reached)")
            continue
        header = f"### FILE: {path}"
        file_lines = [header]
        rows = parse_patch(patch)
        emitted = 0
        for row in rows:
            line = format_row(row)
            if size + len(line) + 1 > max_bytes:
                truncated = True
                file_lines.append("### TRUNCATED: diff size cap reached; remaining lines omitted")
                break
            file_lines.append(line)
            size += len(line) + 1
            emitted += 1
            if row.kind == "-" and row.old is not None:
                valid.setdefault(path, {}).setdefault("LEFT", {})[row.old] = row.hunk
            elif row.new is not None:
                valid.setdefault(path, {}).setdefault("RIGHT", {})[row.new] = row.hunk
        if emitted:
            out.extend(file_lines)
            reviewed.append(path)
    out.extend(notes)
    return "\n".join(out) + ("\n" if out else ""), valid, reviewed


def valid_lines_to_json(valid: ValidLines) -> dict[str, Any]:
    return {p: {s: {str(n): h for n, h in m.items()} for s, m in sides.items()} for p, sides in valid.items()}


def valid_lines_from_json(raw: dict[str, Any]) -> ValidLines:
    return {p: {s: {int(n): int(h) for n, h in m.items()} for s, m in sides.items()} for p, sides in raw.items()}


# --------------------------------------------------------------------------- #
# prepare
# --------------------------------------------------------------------------- #
def fetch_compare_files(client: GitHubClient, repo: str, base_ref: str, head_sha: str) -> list[dict[str, Any]]:
    """Changed files for base...head, pinned to an immutable head sha.

    Why compare instead of /pulls/{n}/files: the compare URL names the exact
    head commit, so the diff we annotate, the line numbers we validate and the
    `commit_id` we post against can never disagree even if someone pushes while
    we run. /pulls/{n}/files always serves the *current* head. Why base *ref*
    and not base.sha: the PR payload's base.sha can be stale once the base
    branch advances; `base_ref...head` is a three-dot (merge-base) diff against
    the current base tip, which is what the PR "Files" tab shows.

    Single request on purpose: the compare API returns `files` ONLY on page 1,
    capped at 300 files, with no truncation flag; page/per_page paginate
    *commits*. (docs.github.com/en/rest/commits/commits#compare-two-commits)
    The caller detects the cap by comparing against the PR's changed_files.
    per_page=1 keeps the unused commit list small.
    """
    spec = urllib.parse.quote(f"{base_ref}...{head_sha}", safe="/.")
    data = client.request("GET", f"/repos/{repo}/compare/{spec}?per_page=1")
    return list(data.get("files", []))


def prepare(client: GitHubClient, repo: str, pr_number: int, excluded: list[str], out_dir: Path) -> dict[str, Any]:
    pr = client.request("GET", f"/repos/{repo}/pulls/{pr_number}")
    head_sha = validate_sha(pr["head"]["sha"])
    base_ref = str(pr["base"]["ref"])
    files = fetch_compare_files(client, repo, base_ref, head_sha)
    diff_text, valid, reviewed = build_diff(files, excluded)
    # The compare API silently stops at 300 files; never let a partial review
    # look complete. Tell the model (in the diff) and the reader (via post).
    changed = pr.get("changed_files")
    files_omitted = max(0, changed - len(files)) if isinstance(changed, int) else 0
    if files_omitted:
        diff_text += (
            f"### OMITTED: {files_omitted} changed file(s) were not returned by the "
            "GitHub compare API (300-file cap) and were NOT reviewed\n"
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    skip = not reviewed
    (out_dir / "pr.diff").write_text(diff_text, encoding="utf-8")
    # title/body are attacker-controlled: they're passed to the model as data only.
    context = {
        "repository": repo,
        "pull_request_number": pr_number,
        "head_sha": head_sha,
        "files_omitted": files_omitted,
        "title": str(pr.get("title") or ""),
        "body": str(pr.get("body") or "")[:MAX_BODY_CHARS],
    }
    (out_dir / "context.json").write_text(json.dumps(context, indent=2), encoding="utf-8")
    (out_dir / "valid_lines.json").write_text(json.dumps(valid_lines_to_json(valid)), encoding="utf-8")

    result = {"skip": skip, "head_sha": head_sha, "files": reviewed, "files_omitted": files_omitted}
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as fh:
            fh.write(f"skip={'true' if skip else 'false'}\nhead_sha={head_sha}\n")
    return result


# --------------------------------------------------------------------------- #
# post: model-output parsing, validation, posting
# --------------------------------------------------------------------------- #
def parse_model_output(text: str) -> dict[str, Any] | None:
    """Extract the first JSON object from the model's text, tolerating fences/prose."""
    text = text.strip()
    if not text:
        return None
    decoder = json.JSONDecoder()
    # Try every '{' as a start: handles ```json fences and chatty preambles
    # without a fence-stripping regex that mangles backticks inside JSON strings.
    for m in re.finditer(r"\{", text):
        try:
            obj, _ = decoder.raw_decode(text[m.start():])
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def neutralize_mentions(text: str) -> str:
    """Insert a zero-width space after '@' so injected text can't ping users/teams.

    Fenced code blocks are left alone: GitHub doesn't notify for mentions in
    code, and a ZWSP inside a ```suggestion block would corrupt the patch.
    """
    out: list[str] = []
    in_fence = False
    for line in text.split("\n"):
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
            out.append(line)
        elif in_fence:
            out.append(line)
        else:
            out.append(re.sub(r"@(?=[A-Za-z0-9_])", "@" + ZWSP, line))
    return "\n".join(out)


@dataclass
class Finding:
    path: str
    line: int
    side: str
    body: str
    start_line: int | None = None


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def validate_comments(
    raw: Any, valid: ValidLines, excluded: list[str]
) -> tuple[list[Finding], list[str]]:
    """Split model comments into (placeable, unplaced-descriptions).

    A comment is placeable only if its (path, side, line) is a line we showed
    the model, and any start_line is on the same side, in the same hunk and
    strictly before `line`. Anything else would 422 the whole review.
    """
    placed: list[Finding] = []
    unplaced: list[str] = []
    if not isinstance(raw, list):
        return placed, unplaced
    for item in raw:
        if not isinstance(item, dict):
            continue
        body = item.get("body")
        if not isinstance(body, str) or not body.strip():
            continue
        body = body.strip()[:MAX_COMMENT_CHARS]
        path, line = item.get("path"), item.get("line")
        side = str(item.get("side") or "RIGHT").upper()
        start = item.get("start_line")
        label = f"`{path}`" + (f" line {line}" if line is not None else "")
        sides = valid.get(path, {}) if isinstance(path, str) else {}
        lines = sides.get(side, {}) if side in ("LEFT", "RIGHT") else {}
        ok = (
            isinstance(path, str)
            and not is_excluded(path, excluded)
            and _is_int(line)
            and line in lines
        )
        if ok and start is not None:
            ok = _is_int(start) and start < line and lines.get(start) == lines[line]
        if not ok:
            unplaced.append(f"- {label}: {body}")
        elif len(placed) >= MAX_COMMENTS:
            unplaced.append(f"- {label} (over the {MAX_COMMENTS}-comment cap): {body}")
        else:
            placed.append(Finding(path, line, side, body, start if _is_int(start) else None))
    return placed, unplaced


def render_body(summary: str, unplaced: list[str], head_sha: str, note: str = "") -> str:
    parts = ["## 📋 Review Summary", "", summary.strip()[:MAX_SUMMARY_CHARS] or "_No summary provided._"]
    if note:
        parts += ["", note]
    if unplaced:
        parts += ["", "## 📌 Unplaced findings", "", "\n".join(unplaced)]
    parts += ["", "---", f"_Automated review by Gemini of `{head_sha[:7]}`. Findings may be wrong; verify before acting._"]
    body = "\n".join(parts)
    # Neutralise AFTER assembly so our own footer/labels are covered too.
    return neutralize_mentions(body)[:MAX_REVIEW_BODY_CHARS]


def build_payload(findings: list[Finding], body: str, head_sha: str) -> dict[str, Any]:
    comments: list[dict[str, Any]] = []
    for f in findings:
        c: dict[str, Any] = {
            "path": f.path,
            "line": f.line,
            "side": f.side,
            "body": neutralize_mentions(f.body),
        }
        if f.start_line is not None:
            c.update(start_line=f.start_line, start_side=f.side)
        comments.append(c)
    # event is hard-coded: the model cannot approve or request changes, and a
    # one-shot review (no pending state) can't go stale between API calls.
    return {"commit_id": head_sha, "event": "COMMENT", "body": body, "comments": comments}


def post_review(
    client: GitHubClient | None,
    repo: str,
    pr_number: int,
    head_sha: str,
    model_output: str,
    valid: ValidLines,
    excluded: list[str],
    run_url: str = "",
    coverage_note: str = "",
) -> dict[str, Any]:
    """Build and POST the review. Returns the payload that was (or would be) sent.

    coverage_note (e.g. files omitted by the API cap) is added to every body
    variant so a partial review is always labelled as partial.
    """
    parsed = parse_model_output(model_output)
    fallback: tuple[str, list[Finding], list[str]] | None = None
    if parsed is None:
        tail = f" See the [workflow run]({run_url})." if run_url else ""
        body = render_body(
            "Gemini returned no usable output (it could not be parsed as the expected JSON, "
            f"or the model step failed).{tail}",
            [],
            head_sha,
            coverage_note,
        )
        payload = build_payload([], body, head_sha)
    else:
        summary = parsed.get("summary")
        summary = summary if isinstance(summary, str) else ""
        placed, unplaced = validate_comments(parsed.get("comments"), valid, excluded)
        payload = build_payload(placed, render_body(summary, unplaced, head_sha, coverage_note), head_sha)
        fallback = (summary, placed, unplaced)

    if client is None:  # --dry-run
        return payload
    path = f"/repos/{repo}/pulls/{pr_number}/reviews"
    try:
        client.request("POST", path, payload)
    except ApiError as exc:
        # 422 = some inline position was rejected (e.g. the base moved so the
        # line isn't in GitHub's diff after all). Don't lose the review: repost
        # once as a body-only review with every finding listed inline.
        if exc.status != 422 or not payload["comments"] or fallback is None:
            raise
        summary, placed, unplaced = fallback
        moved = [f"- `{f.path}` line {f.line} ({f.side}): {f.body}" for f in placed] + unplaced
        note = "\n\n".join(filter(None, [
            coverage_note, "_Inline placement was rejected by GitHub, so all findings are listed here._"
        ]))
        payload = build_payload([], render_body(summary, moved, head_sha, note), head_sha)
        client.request("POST", path, payload)
    return payload


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def cmd_prepare(args: argparse.Namespace) -> int:
    repo = validate_repo(require_env("REPOSITORY"))
    pr_number = validate_pr_number(require_env("PR_NUMBER"))
    client = GitHubClient(require_env("GITHUB_TOKEN"), os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    excluded = parse_excluded(os.environ.get("EXCLUDED_PATHS", ""))
    result = prepare(client, repo, pr_number, excluded, Path(args.out))
    print(json.dumps(result))
    return 0


def cmd_post(args: argparse.Namespace) -> int:
    repo = validate_repo(require_env("REPOSITORY"))
    pr_number = validate_pr_number(require_env("PR_NUMBER"))
    head_sha = validate_sha(require_env("HEAD_SHA"))
    excluded = parse_excluded(os.environ.get("EXCLUDED_PATHS", ""))
    valid = valid_lines_from_json(json.loads((Path(args.dir) / "valid_lines.json").read_text(encoding="utf-8")))
    ctx = json.loads((Path(args.dir) / "context.json").read_text(encoding="utf-8"))
    omitted = ctx.get("files_omitted", 0)
    coverage_note = (
        f"> [!WARNING]\n> {omitted} changed file(s) exceeded the GitHub compare API's 300-file cap and were not reviewed."
        if isinstance(omitted, int) and omitted > 0 else ""
    )
    client = None if args.dry_run else GitHubClient(
        require_env("GITHUB_TOKEN"), os.environ.get("GITHUB_API_URL", "https://api.github.com")
    )
    payload = post_review(
        client, repo, pr_number, head_sha, os.environ.get("GEMINI_OUTPUT", ""),
        valid, excluded, os.environ.get("RUN_URL", ""), coverage_note,
    )
    if args.dry_run:
        print(json.dumps(payload, indent=2))
    else:
        print(f"posted COMMENT review with {len(payload['comments'])} inline comment(s)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--out", default=DEFAULT_DIR)
    p.set_defaults(func=cmd_prepare)
    q = sub.add_parser("post")
    q.add_argument("--dir", default=DEFAULT_DIR)
    q.add_argument("--dry-run", action="store_true", help="print the payload instead of POSTing")
    q.set_defaults(func=cmd_post)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
