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


class FakeTransport:
    """Replaces urllib_transport: pops queued responses/errors, records calls."""

    def __init__(self, *results: Any) -> None:
        self.results = list(results)
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def __call__(self, url: str, api_key: str, body: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((url, api_key, body))
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def ok_resp(text: str = '{"summary":"s","comments":[]}', **kw: Any) -> dict[str, Any]:
    return {
        "candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 3100, "candidatesTokenCount": 900,
                          "thoughtsTokenCount": 600, "totalTokenCount": 4600},
        **kw,
    }


class ReviewTests(unittest.TestCase):
    KEY = "SECRET-KEY-123"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        (self.dir / "context.json").write_text('{"title": "T"}', encoding="utf-8")
        (self.dir / "pr.diff").write_text("### FILE: a.py\nL 1 R 1 | +x\n", encoding="utf-8")
        self.prompt = self.dir / "prompt.md"
        self.prompt.write_text("SYSTEM PROMPT", encoding="utf-8")
        self.sleeps: list[float] = []

    def run_review(self, *results: Any) -> tuple[bool, FakeTransport]:
        t = FakeTransport(*results)
        done = gr.review(t, self.KEY, "gemini-3.8-flash", self.prompt, self.dir, self.sleeps.append)  # type: ignore[arg-type]
        return done, t

    def test_request_body_shape(self) -> None:
        done, t = self.run_review(ok_resp())
        self.assertTrue(done)
        url, key, body = t.calls[0]
        self.assertEqual(url, "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent")
        self.assertNotIn(self.KEY, url)  # key travels in a header, not the URL
        self.assertEqual(key, self.KEY)
        self.assertNotIn(self.KEY, json.dumps(body))
        self.assertEqual(body["systemInstruction"]["parts"][0]["text"], "SYSTEM PROMPT")
        self.assertEqual(len(body["contents"]), 1)
        user = body["contents"][0]["parts"][0]["text"]
        self.assertIn("untrusted", user)
        self.assertIn('{"title": "T"}', user)
        self.assertIn("### FILE: a.py", user)
        gc = body["generationConfig"]
        self.assertEqual(gc["responseMimeType"], "application/json")
        self.assertEqual(gc["responseJsonSchema"], gr.REVIEW_SCHEMA)
        self.assertEqual(gc["responseJsonSchema"]["properties"]["comments"]["items"]["properties"]["side"]["enum"], ["LEFT", "RIGHT"])
        self.assertEqual(gc["thinkingConfig"], {"thinkingLevel": "LOW"})
        self.assertEqual(gc["maxOutputTokens"], 8192)
        self.assertLessEqual(gc["temperature"], 0.3)
        self.assertNotIn("tools", body)

    def test_success_writes_output_and_usage(self) -> None:
        self.run_review(ok_resp())
        self.assertEqual(json.loads((self.dir / "model_output.json").read_text(encoding="utf-8"))["summary"], "s")
        self.assertEqual(json.loads((self.dir / "usage.json").read_text(encoding="utf-8")), {
            "model": "gemini-3.8-flash", "input_tokens": 3100, "output_tokens": 900,
            "thinking_tokens": 600, "total_tokens": 4600})

    def test_usage_parsing_tolerates_junk(self) -> None:
        u = gr.parse_usage({"usageMetadata": {"promptTokenCount": "x", "candidatesTokenCount": -1}}, "m")
        self.assertEqual((u["input_tokens"], u["output_tokens"], u["thinking_tokens"]), (0, 0, 0))
        self.assertEqual(gr.parse_usage(None, "m")["total_tokens"], 0)

    def test_retry_once_honours_retry_after(self) -> None:
        done, t = self.run_review(gr.GeminiHttpError(429, "slow down", retry_after=7), ok_resp())
        self.assertTrue(done)
        self.assertEqual((len(t.calls), self.sleeps), (2, [7.0]))

    def test_retry_after_is_capped_and_default_backoff(self) -> None:
        self.run_review(gr.GeminiHttpError(503, "x", retry_after=999), ok_resp())
        self.run_review(gr.GeminiHttpError(500, "x"), ok_resp())
        self.assertEqual(self.sleeps, [gr.MAX_RETRY_WAIT_S, 2.0])

    def test_second_failure_gives_up(self) -> None:
        done, t = self.run_review(gr.GeminiHttpError(503, "a"), gr.GeminiHttpError(503, "b"))
        self.assertFalse(done)
        self.assertEqual(len(t.calls), 2)
        self.assertFalse((self.dir / "model_output.json").exists())

    def test_non_retryable_error_not_retried(self) -> None:
        done, t = self.run_review(gr.GeminiHttpError(400, "bad request"))
        self.assertFalse(done)
        self.assertEqual((len(t.calls), self.sleeps), (1, []))

    def test_failure_modes_write_no_output(self) -> None:
        cases = {
            "no candidates": {"candidates": []},
            "blocked prompt": {"promptFeedback": {"blockReason": "SAFETY"}},
            "safety finish": {"candidates": [{"finishReason": "SAFETY"}]},
            "max tokens": {"candidates": [{"content": {"parts": [{"text": "{\"summ"}]}, "finishReason": "MAX_TOKENS"}]},
            "empty text": {"candidates": [{"content": {"parts": [{"text": "  "}]}, "finishReason": "STOP"}]},
            "thought only": {"candidates": [{"content": {"parts": [{"text": "hmm", "thought": True}]}, "finishReason": "STOP"}]},
        }
        for name, resp in cases.items():
            # stale output from a previous run must be removed too
            (self.dir / "model_output.json").write_text("STALE", encoding="utf-8")
            done, _ = self.run_review(resp)
            self.assertFalse(done, name)
            self.assertFalse((self.dir / "model_output.json").exists(), name)

    def test_missing_input_file_fails_softly(self) -> None:
        (self.dir / "pr.diff").unlink()
        done, t = self.run_review()
        self.assertFalse(done)
        self.assertEqual(t.calls, [])

    def test_block_reason_in_log_but_key_never_logged(self) -> None:
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.run_review(gr.GeminiHttpError(403, "API key not valid"))
            self.run_review({"promptFeedback": {"blockReason": "SAFETY"}})
        self.assertNotIn(self.KEY, buf.getvalue())
        self.assertIn("blockReason=SAFETY", buf.getvalue())

    def test_bad_model_id_rejected(self) -> None:
        with self.assertRaises(SystemExit):
            gr.call_gemini(FakeTransport(), "k", "../evil?x=1", {})  # type: ignore[arg-type]


class FooterAndPostInputTests(unittest.TestCase):
    USAGE = {"model": "gemini-3.8-flash", "input_tokens": 3100, "output_tokens": 900, "thinking_tokens": 600}

    def test_footer_has_model_and_usage(self) -> None:
        payload = gr.post_review(None, "o/r", 7, SHA, '{"summary":"ok","comments":[]}', {}, [],
                                 model="gemini-3.8-flash", usage=self.USAGE)
        self.assertIn("Gemini `gemini-3.8-flash` · 3.1k in / 900 out (600 thinking) · reviewed `aaaaaaa`", payload["body"])

    def test_footer_on_failure_note_and_without_usage(self) -> None:
        bad = gr.post_review(None, "o/r", 7, SHA, "", {}, [], model="gemini-3.8-flash", usage=self.USAGE)
        self.assertIn("no usable output", bad["body"])
        self.assertIn("3.1k in", bad["body"])
        plain = gr.post_review(None, "o/r", 7, SHA, "", {}, [])
        self.assertIn("_Gemini · reviewed `aaaaaaa`", plain["body"])

    def test_format_tokens(self) -> None:
        self.assertEqual([gr.format_tokens(x) for x in (0, 999, 1000, 10100, None, -1)], ["0", "999", "1.0k", "10.1k", "?", "?"])

    def test_cmd_post_missing_input_file_means_no_usable_output(self) -> None:
        import contextlib
        import io
        import os
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "valid_lines.json").write_text("{}", encoding="utf-8")
            (Path(d) / "context.json").write_text("{}", encoding="utf-8")
            env = {"REPOSITORY": "o/r", "PR_NUMBER": "7", "HEAD_SHA": SHA}
            buf = io.StringIO()
            with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(buf):
                gr.main(["post", "--dir", d, "--dry-run"])
            self.assertIn("no usable output", json.loads(buf.getvalue())["body"])
            # and with a real input file + usage.json
            (Path(d) / "model_output.json").write_text('{"summary":"fine","comments":[]}', encoding="utf-8")
            (Path(d) / "usage.json").write_text(json.dumps(self.USAGE), encoding="utf-8")
            buf = io.StringIO()
            with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(buf):
                gr.main(["post", "--dir", d, "--dry-run"])
            body = json.loads(buf.getvalue())["body"]
            self.assertIn("fine", body)
            self.assertIn("gemini-3.8-flash", body)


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



class CopilotRound3Tests(unittest.TestCase):
    def test_thinking_config_by_family(self) -> None:
        self.assertEqual(gr.thinking_config("gemini-3.8-flash"), {"thinkingLevel": "LOW"})
        self.assertEqual(gr.thinking_config("gemini-3-flash-preview"), {"thinkingLevel": "LOW"})
        self.assertEqual(gr.thinking_config("gemini-2.5-pro"), {"thinkingBudget": 1024})
        self.assertIsNone(gr.thinking_config("gemma-3-27b-it"))
        body = gr.build_request("s", "{}", "d", "gemini-2.5-flash")
        self.assertNotIn("thinkingLevel", json.dumps(body))
        self.assertNotIn("thinkingConfig", gr.build_request("s", "{}", "d", "learnlm-2.0")["generationConfig"])

    def test_retry_after_forms(self) -> None:
        self.assertEqual(gr.parse_retry_after("7"), 7.0)
        self.assertEqual(gr.parse_retry_after("-3"), 0.0)
        self.assertIsNone(gr.parse_retry_after(None))
        self.assertIsNone(gr.parse_retry_after("soon"))
        now = 1_800_000_000.0  # fixed clock
        date = __import__("email.utils").utils.formatdate(now + 12, usegmt=True)
        self.assertAlmostEqual(gr.parse_retry_after(date, now=now), 12.0, delta=1.0)
        past = __import__("email.utils").utils.formatdate(now - 60, usegmt=True)
        self.assertEqual(gr.parse_retry_after(past, now=now), 0.0)

if __name__ == "__main__":
    unittest.main()
