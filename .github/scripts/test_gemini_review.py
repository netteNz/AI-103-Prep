"""Unit tests for gemini_review.py. Run: python -m unittest discover -s .github/scripts -v"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))
import gemini_review as gr  # noqa: E402

SHA = "a" * 40

PATCH = "\n".join([
    "@@ -10,4 +10,5 @@ def f():",
    " ctx1",
    "-old line",
    "+new line",
    "+added line",
    " ctx2",
    "\\ No newline at end of file",
    "@@ -50,2 +51,2 @@",
    " c3",
    "-gone",
    "+here",
])


class FakeClient:
    """Stands in for GitHubClient; records calls, can raise on the Nth POST."""

    def __init__(self, responses: dict[str, Any] | None = None, fail_first_post: int | None = None) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.responses = responses or {}
        self.fail_first_post = fail_first_post

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        self.calls.append((method, path, body))
        if method == "POST" and self.fail_first_post is not None:
            status, self.fail_first_post = self.fail_first_post, None
            raise gr.ApiError(status, "Unprocessable")
        for prefix, resp in self.responses.items():
            if path.startswith(prefix):
                return resp
        return {}


class ParsePatchTests(unittest.TestCase):
    def test_line_numbers(self) -> None:
        rows = gr.parse_patch(PATCH)
        self.assertEqual([(r.kind, r.old, r.new) for r in rows], [
            (" ", 10, 10), ("-", 11, None), ("+", None, 11), ("+", None, 12), (" ", 12, 13),
            (" ", 50, 51), ("-", 51, None), ("+", None, 52),
        ])
        self.assertEqual([r.hunk for r in rows], [0, 0, 0, 0, 0, 1, 1, 1])

    def test_format_marks_absent_side(self) -> None:
        rows = gr.parse_patch(PATCH)
        self.assertEqual(gr.format_row(rows[1]), "L   11 R    - | -old line")
        self.assertEqual(gr.format_row(rows[2]), "L    - R   11 | +new line")


class BuildDiffTests(unittest.TestCase):
    def files(self) -> list[dict[str, Any]]:
        return [
            {"filename": "src/a.py", "patch": PATCH},
            {"filename": "mslearn-ai-agents/x.py", "patch": PATCH},
            {"filename": "img.png"},  # binary: no patch
        ]

    def test_excludes_and_notes_skips(self) -> None:
        text, valid, reviewed = gr.build_diff(self.files(), ["mslearn-ai-agents"])
        self.assertEqual(reviewed, ["src/a.py"])
        self.assertNotIn("mslearn", text)
        self.assertIn("### FILE: src/a.py", text)
        self.assertIn("### SKIPPED: img.png", text)
        self.assertEqual(sorted(valid["src/a.py"]["RIGHT"]), [10, 11, 12, 13, 51, 52])
        self.assertEqual(sorted(valid["src/a.py"]["LEFT"]), [11, 51])  # removed lines only
        self.assertEqual(valid["src/a.py"]["RIGHT"][52], 1)  # hunk index

    def test_all_excluded_means_nothing_reviewed(self) -> None:
        _, valid, reviewed = gr.build_diff(self.files()[1:2], ["mslearn-ai-agents"])
        self.assertEqual((reviewed, valid), ([], {}))

    def test_exclusion_is_segment_based(self) -> None:
        self.assertTrue(gr.is_excluded("docs/x", ["docs"]))
        self.assertFalse(gr.is_excluded("docs-extra/x", ["docs"]))
        self.assertEqual(gr.parse_excluded("./.github/ a/b/  "), [".github", "a/b"])

    def test_truncation_only_registers_emitted_lines(self) -> None:
        text, valid, _ = gr.build_diff([{"filename": "a.py", "patch": PATCH}], [], max_bytes=60)
        self.assertIn("### TRUNCATED", text)
        emitted_right = valid["a.py"].get("RIGHT", {})
        self.assertNotIn(52, emitted_right)
        self.assertLess(len(emitted_right), 6)

    def test_valid_lines_json_roundtrip(self) -> None:
        _, valid, _ = gr.build_diff(self.files()[:1], [])
        self.assertEqual(gr.valid_lines_from_json(json.loads(json.dumps(gr.valid_lines_to_json(valid)))), valid)


class ParseModelOutputTests(unittest.TestCase):
    def test_plain_fenced_and_chatty(self) -> None:
        obj = {"summary": "ok", "comments": []}
        raw = json.dumps(obj)
        self.assertEqual(gr.parse_model_output(raw), obj)
        self.assertEqual(gr.parse_model_output(f"```json\n{raw}\n```"), obj)
        self.assertEqual(gr.parse_model_output(f"Sure! {{not json}} here:\n{raw}\nbye"), obj)

    def test_backticks_inside_strings_survive(self) -> None:
        obj = {"summary": "use ```code``` here", "comments": []}
        self.assertEqual(gr.parse_model_output("```json\n" + json.dumps(obj) + "\n```"), obj)

    def test_garbage(self) -> None:
        for bad in ("", "no json", "[1,2]", "{broken"):
            self.assertIsNone(gr.parse_model_output(bad))


class ValidateCommentsTests(unittest.TestCase):
    def setUp(self) -> None:
        _, self.valid, _ = gr.build_diff([{"filename": "src/a.py", "patch": PATCH}], [])

    def c(self, **kw: Any) -> dict[str, Any]:
        base = {"path": "src/a.py", "line": 11, "side": "RIGHT", "body": "hi"}
        return {**base, **kw}

    def run_v(self, items: list[Any], excluded: list[str] | None = None) -> tuple[list[gr.Finding], list[str]]:
        return gr.validate_comments(items, self.valid, excluded or [])

    def test_valid_and_defaults(self) -> None:
        placed, unplaced = self.run_v([self.c(), {"path": "src/a.py", "line": 11, "body": "x"}])
        self.assertEqual(len(placed), 2)
        self.assertEqual(unplaced, [])
        self.assertEqual(placed[1].side, "RIGHT")

    def test_rejections_go_to_unplaced(self) -> None:
        bad = [
            self.c(path="other.py"),
            self.c(line=999),
            self.c(line=11, side="LEFT"),  # 11 is a removed line on LEFT -> valid
            self.c(line=10, side="LEFT"),  # context line not valid on LEFT
            self.c(side="MIDDLE"),
            self.c(line="11"),
            self.c(line=True),
            self.c(body="  "),
        ]
        placed, unplaced = self.run_v(bad)
        self.assertEqual([f.line for f in placed], [11])  # only the LEFT/11 one
        self.assertEqual(len(unplaced), 6)  # the blank body is dropped silently

    def test_start_line_rules(self) -> None:
        ok, _ = self.run_v([self.c(line=12, start_line=10)])
        self.assertEqual(ok[0].start_line, 10)
        for start in (12, 13, 51, 1000, "10"):  # not before / other hunk / invalid / wrong type
            placed, unplaced = self.run_v([self.c(line=12, start_line=start)])
            self.assertEqual((placed, len(unplaced)), ([], 1), start)

    def test_excluded_path_rejected(self) -> None:
        placed, unplaced = self.run_v([self.c()], excluded=["src"])
        self.assertEqual((placed, len(unplaced)), ([], 1))

    def test_comment_cap_and_body_clamp(self) -> None:
        many = [self.c(body="y" * 5000) for _ in range(gr.MAX_COMMENTS + 3)]
        placed, unplaced = self.run_v(many)
        self.assertEqual(len(placed), gr.MAX_COMMENTS)
        self.assertEqual(len(unplaced), 3)
        self.assertEqual(len(placed[0].body), gr.MAX_COMMENT_CHARS)

    def test_non_list_and_junk_items(self) -> None:
        self.assertEqual(self.run_v("nope"), ([], []))  # type: ignore[arg-type]
        self.assertEqual(self.run_v([1, None, "x"]), ([], []))


class MentionTests(unittest.TestCase):
    def test_neutralized_outside_code_only(self) -> None:
        z = gr.ZWSP
        self.assertEqual(gr.neutralize_mentions("hi @bob and @org/team"), f"hi @{z}bob and @{z}org/team")
        self.assertEqual(gr.neutralize_mentions("a@ b"), "a@ b")  # lone @ untouched
        fenced = "```suggestion\n@decorator\n```\n@bob"
        self.assertEqual(gr.neutralize_mentions(fenced), f"```suggestion\n@decorator\n```\n@{z}bob")


class PostReviewTests(unittest.TestCase):
    def setUp(self) -> None:
        _, self.valid, _ = gr.build_diff([{"filename": "src/a.py", "patch": PATCH}], [])
        self.out = json.dumps({
            "summary": "Looks fine @alice",
            "comments": [
                {"path": "src/a.py", "line": 12, "side": "RIGHT", "body": "🟡 ping @bob"},
                {"path": "nope.py", "line": 1, "side": "RIGHT", "body": "🟠 unplaced"},
            ],
        })

    def post(self, client: FakeClient, output: str | None = None) -> dict[str, Any]:
        return gr.post_review(client, "o/r", 7, SHA, self.out if output is None else output, self.valid, [], "https://run")  # type: ignore[arg-type]

    def test_happy_path_payload(self) -> None:
        client = FakeClient()
        self.post(client)
        method, path, body = client.calls[0]
        self.assertEqual((method, path), ("POST", "/repos/o/r/pulls/7/reviews"))
        self.assertEqual(body["event"], "COMMENT")
        self.assertEqual(body["commit_id"], SHA)
        self.assertEqual(len(body["comments"]), 1)
        self.assertEqual(body["comments"][0]["body"], f"🟡 ping @{gr.ZWSP}bob")
        self.assertIn(f"@{gr.ZWSP}alice", body["body"])
        self.assertIn("Unplaced findings", body["body"])
        self.assertIn("unplaced", body["body"])
        self.assertIn("aaaaaaa", body["body"])  # short sha footer

    def test_event_cannot_be_overridden_by_model(self) -> None:
        client = FakeClient()
        self.post(client, json.dumps({"summary": "s", "event": "APPROVE", "comments": [], "commit_id": "x"}))
        self.assertEqual(client.calls[0][2]["event"], "COMMENT")
        self.assertEqual(client.calls[0][2]["commit_id"], SHA)

    def test_multiline_comment_sets_start_side(self) -> None:
        out = json.dumps({"summary": "s", "comments": [
            {"path": "src/a.py", "line": 12, "start_line": 10, "side": "RIGHT", "body": "b"}]})
        client = FakeClient()
        self.post(client, out)
        c = client.calls[0][2]["comments"][0]
        self.assertEqual((c["start_line"], c["start_side"]), (10, "RIGHT"))

    def test_422_retries_once_body_only(self) -> None:
        client = FakeClient(fail_first_post=422)
        self.post(client)
        self.assertEqual(len(client.calls), 2)
        retry = client.calls[1][2]
        self.assertEqual(retry["comments"], [])
        self.assertEqual(retry["event"], "COMMENT")
        self.assertIn("src/a.py", retry["body"])  # placed finding moved into body
        self.assertIn("rejected by GitHub", retry["body"])

    def test_non_422_error_propagates(self) -> None:
        with self.assertRaises(gr.ApiError):
            self.post(FakeClient(fail_first_post=500))

    def test_422_without_inline_comments_is_not_retried(self) -> None:
        with self.assertRaises(gr.ApiError):
            self.post(FakeClient(fail_first_post=422), json.dumps({"summary": "s", "comments": []}))

    def test_unparseable_output_posts_note(self) -> None:
        client = FakeClient()
        self.post(client, "total garbage")
        body = client.calls[0][2]
        self.assertEqual(body["comments"], [])
        self.assertEqual(body["event"], "COMMENT")
        self.assertIn("no usable output", body["body"])
        self.assertIn("https://run", body["body"])

    def test_dry_run_makes_no_calls(self) -> None:
        payload = gr.post_review(None, "o/r", 7, SHA, self.out, self.valid, [])
        self.assertEqual(payload["event"], "COMMENT")


class PrepareTests(unittest.TestCase):
    def test_prepare_writes_files_and_pins_head(self) -> None:
        client = FakeClient({
            "/repos/o/r/pulls/7": {"head": {"sha": SHA}, "base": {"ref": "main"}, "title": "T @x", "body": "B" * 20000},
            "/repos/o/r/compare/": {"files": [
                {"filename": "src/a.py", "patch": PATCH},
                {"filename": "mslearn-ai-studio/q.py", "patch": PATCH},
            ]},
        })
        with tempfile.TemporaryDirectory() as d:
            res = gr.prepare(client, "o/r", 7, ["mslearn-ai-studio"], Path(d))  # type: ignore[arg-type]
            self.assertEqual((res["skip"], res["head_sha"], res["files"]), (False, SHA, ["src/a.py"]))
            ctx = json.loads((Path(d) / "context.json").read_text(encoding="utf-8"))
            self.assertEqual(len(ctx["body"]), gr.MAX_BODY_CHARS)
            self.assertEqual(ctx["head_sha"], SHA)
            self.assertNotIn("mslearn", (Path(d) / "pr.diff").read_text(encoding="utf-8"))
            vl = json.loads((Path(d) / "valid_lines.json").read_text(encoding="utf-8"))
            self.assertEqual(list(vl), ["src/a.py"])
        # compare is addressed by the immutable head sha, not the PR number
        self.assertIn(f"main...{SHA}", client.calls[1][1])

    def test_skip_when_everything_excluded(self) -> None:
        client = FakeClient({
            "/repos/o/r/pulls/7": {"head": {"sha": SHA}, "base": {"ref": "main"}},
            "/repos/o/r/compare/": {"files": [{"filename": "labs/x.py", "patch": PATCH}]},
        })
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(gr.prepare(client, "o/r", 7, ["labs"], Path(d))["skip"])  # type: ignore[arg-type]

    def test_compare_cap_is_flagged_not_silent(self) -> None:
        # PR reports 305 changed files but compare returns only 2: the gap must
        # be visible to the model (pr.diff) and recorded for post (context.json).
        client = FakeClient({
            "/repos/o/r/pulls/7": {"head": {"sha": SHA}, "base": {"ref": "main"}, "changed_files": 305},
            "/repos/o/r/compare/": {"files": [{"filename": "src/a.py", "patch": PATCH},
                                              {"filename": "src/b.py", "patch": PATCH}]},
        })
        with tempfile.TemporaryDirectory() as d:
            res = gr.prepare(client, "o/r", 7, [], Path(d))  # type: ignore[arg-type]
            self.assertEqual(res["files_omitted"], 303)
            self.assertIn("OMITTED: 303", (Path(d) / "pr.diff").read_text(encoding="utf-8"))
            self.assertEqual(json.loads((Path(d) / "context.json").read_text(encoding="utf-8"))["files_omitted"], 303)
        # one compare call only: files are page-1-only in the compare API
        self.assertEqual(sum("/compare/" in c[1] for c in client.calls), 1)

    def test_coverage_note_lands_in_review_body(self) -> None:
        out = json.dumps({"summary": "ok", "comments": []})
        payload = gr.post_review(None, "o/r", 7, SHA, out, {}, [], coverage_note="303 file(s) not reviewed")
        self.assertIn("303 file(s) not reviewed", payload["body"])
        bad = gr.post_review(None, "o/r", 7, SHA, "garbage", {}, [], coverage_note="303 file(s) not reviewed")
        self.assertIn("303 file(s) not reviewed", bad["body"])

    def test_bad_head_sha_rejected(self) -> None:
        client = FakeClient({"/repos/o/r/pulls/7": {"head": {"sha": "xyz\nevil=1"}, "base": {"ref": "main"}}})
        with tempfile.TemporaryDirectory() as d, self.assertRaises(SystemExit):
            gr.prepare(client, "o/r", 7, [], Path(d))  # type: ignore[arg-type]


class EdgeValidationTests(unittest.TestCase):
    def test_validators(self) -> None:
        self.assertEqual(gr.validate_repo("netteNz/AI-103-Prep"), "netteNz/AI-103-Prep")
        for bad in ("noslash", "a/b/c", "a/b; rm", ""):
            with self.assertRaises(SystemExit):
                gr.validate_repo(bad)
        for bad in ("0", "-1", "1; x", "", "1.5"):
            with self.assertRaises(SystemExit):
                gr.validate_pr_number(bad)
        self.assertEqual(gr.validate_pr_number("12"), 12)


if __name__ == "__main__":
    unittest.main()
