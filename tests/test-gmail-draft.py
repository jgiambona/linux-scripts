#!/usr/bin/env python3
"""Offline tests for gmail-draft's message building. Stdlib only, no network:
the token is None, so no signature is fetched, and the Gmail API is stubbed."""

import argparse
import base64
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import sys
import tempfile
import time
import unittest
from email import policy
from email.parser import BytesParser
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True  # loading the extensionless script would leave __pycache__/ in the repo
_loader = importlib.machinery.SourceFileLoader("gmail_draft", os.path.join(REPO_ROOT, "gmail-draft"))
gd = importlib.util.module_from_spec(importlib.util.spec_from_loader("gmail_draft", _loader))
_loader.exec_module(gd)

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


class MessageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def write(self, name, data):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)
        return path

    def image(self, name="chart.png", data=PNG):
        return self.write(name, data)

    def args(self, html=None, inline=None, attach=None):
        return argparse.Namespace(
            to=["a@example.com"], cc=None, bcc=None, subject="Test",
            body_file=self.write("body.txt", "Plain body\n"),
            html_file=self.write("body.html", html) if html is not None else None,
            attach=attach, inline=inline, no_signature=True, reply_to=None,
        )

    def raw(self, *a, **kw):
        return gd.serialise(gd.build_message(self.args(*a, **kw), None)[0])

    def parsed(self, *a, **kw):
        return BytesParser(policy=policy.default).parsebytes(self.raw(*a, **kw))

    def refuses(self, fn, *a, **kw):
        """Run fn, which must die(); return what it printed to stderr."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            fn(*a, **kw)
        return err.getvalue()

    def refused(self, *a, **kw):
        return self.refuses(gd.build_message, self.args(*a, **kw), None)


def types_of(parsed):
    return [p.get_content_type() for p in parsed.walk()]


def ids_of(parsed):
    return [p["Content-ID"] for p in parsed.walk() if p["Content-ID"]]


class InlineImages(MessageTest):
    def test_image_is_related_to_the_html_part_and_shown_inline(self):
        parsed = self.parsed('<p>Hi</p><img src="cid:chart.png">', [self.image()])
        self.assertEqual(types_of(parsed),
                         ["multipart/alternative", "text/plain", "multipart/related", "text/html", "image/png"])
        image = [p for p in parsed.walk() if p.get_content_type() == "image/png"][0]
        self.assertEqual(image["Content-ID"], "<chart.png>")
        self.assertEqual(image.get_content_disposition(), "inline")
        self.assertEqual(image.get_content(), PNG)
        self.assertEqual(gd.inline_ids(gd.serialise(parsed)), {"chart.png"})

    def test_inline_and_attachment_together(self):
        report = self.write("report.pdf", b"%PDF-1.4")
        parsed = self.parsed('<img src="cid:chart.png">', [self.image()], [report])
        self.assertEqual(ids_of(parsed), ["<chart.png>"])
        self.assertEqual([p.get_filename() for p in parsed.iter_attachments()], ["report.pdf"])

    def test_without_inline_the_message_is_unchanged(self):
        self.assertEqual(types_of(self.parsed("<p>Hi</p>")), ["multipart/alternative", "text/plain", "text/html"])

    def test_without_inline_a_quoted_cid_is_left_alone(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            parsed = self.parsed('<p>Thanks</p><blockquote><img src="cid:ii_abc123"></blockquote>')
        self.assertEqual(types_of(parsed), ["multipart/alternative", "text/plain", "text/html"])
        self.assertEqual(err.getvalue(), "")

    def test_a_cid_with_no_image_behind_it_warns_but_sends(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            parsed = self.parsed('<img src="cid:chart.png"><img src="cid:other.png">', [self.image()])
        self.assertEqual(ids_of(parsed), ["<chart.png>"])
        self.assertIn("warning: the HTML shows cid:other.png", err.getvalue())

    def test_a_commented_out_cid_is_not_a_reference(self):
        msg = self.refused('<!-- <img src="cid:chart.png"> -->', [self.image()])
        self.assertIn("chart.png is not shown in the HTML", msg)

    def test_an_outlook_conditional_comment_is_shown(self):
        parsed = self.parsed('<!--[if mso]><v:image src="cid:chart.png"/><![endif]-->', [self.image()])
        self.assertEqual(ids_of(parsed), ["<chart.png>"])

    def test_encoded_and_unquoted_references_match_their_file(self):
        for html in ('<img src="cid:chart&#46;png">',
                     '<td style="background:url(&quot;cid:chart.png&quot;)">',
                     "<img src=cid:chart.png/>"):
            with self.subTest(html=html):
                self.assertEqual(ids_of(self.parsed(html, [self.image()])), ["<chart.png>"])

    def test_many_unclosed_comments_are_scanned_quickly(self):
        started = time.monotonic()
        gd.visible_html("<!--" * 50000)
        self.assertLess(time.monotonic() - started, 1.0)

    def test_refuses_inline_without_html(self):
        self.assertIn("needs --html-file", self.refused(inline=[self.image()]))

    def test_refuses_an_image_the_html_never_shows(self):
        self.assertIn("chart.png is not shown in the HTML", self.refused("<p>no image</p>", [self.image()]))

    def test_accepts_each_type_mail_clients_show_whatever_the_extension(self):
        for name, data, ctype in (("photo.jpg", b"\xff\xd8\xff\xe0JFIF", "image/jpeg"),
                                  ("anim.gif", b"GIF89a\x01\x00", "image/gif"),
                                  ("pic.webp", b"RIFF\x1a\x00\x00\x00WEBPVP8 ", "image/webp"),
                                  ("chart.PNG", PNG, "image/png"),
                                  ("chart.bin", PNG, "image/png")):
            with self.subTest(name=name):
                parsed = self.parsed(f'<img src="cid:{name}">', [self.image(name, data)])
                self.assertEqual(types_of(parsed)[-1], ctype)

    def test_refuses_types_mail_clients_do_not_show(self):
        for name, data in (("chart.svg", b"<svg/>"), ("notes.txt", b"hello"), ("chart.png", b""),
                           ("fake.png", b"not a png"), ("sound.webp", b"RIFF\x1a\x00\x00\x00WAVEfmt ")):
            with self.subTest(name=name):
                msg = self.refused(f'<img src="cid:{name}">', [self.image(name, data)])
                self.assertIn("is not a PNG, JPEG, GIF or WebP image", msg)

    def test_a_reference_ending_a_sentence_matches_its_file(self):
        parsed = self.parsed('<p>See cid:chart.png.</p><img src="cid:chart.png">', [self.image()])
        self.assertEqual(ids_of(parsed), ["<chart.png>"])

    def test_a_plain_text_message_has_one_part(self):
        self.assertEqual(types_of(self.parsed()), ["text/plain"])

    def test_refuses_an_unreadable_image(self):
        missing = os.path.join(self.dir, "chart.png")
        self.assertIn("cannot read inline image", self.refused('<img src="cid:chart.png">', [missing]))

    def test_refuses_a_name_that_needs_url_encoding(self):
        self.assertIn("may contain only", self.refused('<img src="cid:my chart.png">', [self.image("my chart.png")]))

    def test_refuses_two_images_with_one_name(self):
        twice = [self.image(), self.image(os.path.join("b", "chart.png"))]
        self.assertIn("two --inline files", self.refused('<img src="cid:chart.png">', twice))


class VerifyStored(MessageTest):
    def stub_store(self, stored):
        def api(method, path, token, body=None):
            self.assertEqual((method, path), ("GET", "/drafts/r1?format=raw"))
            return {"message": {"raw": base64.urlsafe_b64encode(stored).decode()}}
        patcher = mock.patch.object(gd, "api", api)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_passes_when_the_stored_copy_matches(self):
        sent = self.raw('<p><a href="https://example.com/">x</a></p><img src="cid:chart.png">', [self.image()])
        self.stub_store(sent)
        gd.verify_stored("token", "r1", sent)

    def test_refuses_when_the_stored_copy_lost_an_image(self):
        sent = self.raw('<img src="cid:chart.png">', [self.image()])
        self.stub_store(self.raw("<p>no image</p>"))
        self.assertIn("without inline image(s) chart.png", self.refuses(gd.verify_stored, "token", "r1", sent))

    def test_refuses_when_the_stored_copy_turned_an_image_into_an_attachment(self):
        sent = self.raw('<img src="cid:chart.png">', [self.image()])
        self.stub_store(sent.replace(b"Content-Disposition: inline", b"Content-Disposition: attachment"))
        self.assertIn("without inline image(s) chart.png", self.refuses(gd.verify_stored, "token", "r1", sent))

    def test_refuses_when_the_stored_copy_moved_an_image_out_of_related(self):
        sent = self.raw('<img src="cid:chart.png">', [self.image()])
        self.stub_store(sent.replace(b"multipart/related", b"multipart/mixed"))
        self.assertIn("without inline image(s) chart.png", self.refuses(gd.verify_stored, "token", "r1", sent))

    def test_refuses_when_the_stored_copy_rewrote_a_link(self):
        sent = self.raw('<p><a href="https://example.com/">x</a></p>')
        self.stub_store(sent.replace(b"https://example.com/", b"https://www.google.com/url?q=https://example.com/"))
        self.assertIn("redirects", self.refuses(gd.verify_stored, "token", "r1", sent))


class FakeGmail:
    """Stands in for the Gmail API: stores one draft and records every call."""

    def __init__(self, stored=None):
        self.stored, self.calls = stored, []

    def __call__(self, method, path, token, body=None):
        self.calls.append((method, path))
        if (method, path) == ("POST", "/drafts"):
            if self.stored is None:
                self.stored = base64.urlsafe_b64decode(body["message"]["raw"])
            return {"id": "r1", "message": {"id": "m1"}}
        if (method, path) == ("GET", "/drafts/r1?format=metadata"):
            return {"id": "r1", "message": {"labelIds": ["DRAFT"], "payload": {"headers": []}}}
        if (method, path) == ("GET", "/drafts/r1?format=raw"):
            return {"message": {"raw": base64.urlsafe_b64encode(self.stored).decode()}}
        if (method, path) == ("POST", "/drafts/send"):
            return {"id": "m2", "threadId": "t1"}
        raise AssertionError(f"unexpected API call {method} {path}")

    def sent(self):
        return ("POST", "/drafts/send") in self.calls


class Recipients(MessageTest):
    def without_to(self):
        args = self.args()
        args.to = None
        return args

    def test_a_draft_may_leave_to_empty(self):
        msg = gd.build_message(self.without_to(), None)[0]
        self.assertIsNone(msg["To"])
        self.assertEqual(msg["Subject"], "Test")

    def test_send_refuses_a_message_with_no_to(self):
        self.assertIn("send needs --to", self.refuses(gd.build_message, self.without_to(), None, send=True))

    def test_subject_is_still_required(self):
        args = self.args()
        args.subject = None
        self.assertIn("--subject is required", self.refuses(gd.build_message, args, None))


class SendFlows(MessageTest):
    def gmail(self, stored=None):
        fake = FakeGmail(stored)
        for name, value in (("api", fake), ("access_token", lambda: "token")):
            patcher = mock.patch.object(gd, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return fake

    def send_args(self, *a, **kw):
        args = self.args(*a, **kw)
        args.dry_run, args.reply_all = False, False
        return args

    def test_create_and_send_sends_a_draft_that_kept_its_image(self):
        fake = self.gmail()
        with contextlib.redirect_stdout(io.StringIO()):
            gd.cmd_create(self.send_args('<img src="cid:chart.png">', [self.image()]), send=True)
        self.assertTrue(fake.sent())

    def test_create_and_send_never_sends_a_draft_that_lost_its_image(self):
        fake = self.gmail(stored=self.raw("<p>no image</p>"))
        msg = self.refuses(gd.cmd_create, self.send_args('<img src="cid:chart.png">', [self.image()]), send=True)
        self.assertIn("without inline image(s) chart.png", msg)
        self.assertFalse(fake.sent())

    def test_send_draft_sends_a_clean_draft(self):
        fake = self.gmail(stored=self.raw('<p><a href="https://example.com/">x</a></p>'))
        with contextlib.redirect_stdout(io.StringIO()):
            gd.cmd_send_draft(argparse.Namespace(draft="r1", allow_redirects=False))
        self.assertTrue(fake.sent())

    def test_send_draft_refuses_a_rewritten_link_unless_allowed(self):
        rewritten = self.raw('<p><a href="https://www.google.com/url?q=https://example.com/">x</a></p>')
        fake = self.gmail(stored=rewritten)
        self.assertIn("redirects", self.refuses(gd.cmd_send_draft, argparse.Namespace(draft="r1", allow_redirects=False)))
        self.assertFalse(fake.sent())
        with contextlib.redirect_stdout(io.StringIO()):
            gd.cmd_send_draft(argparse.Namespace(draft="r1", allow_redirects=True))
        self.assertTrue(fake.sent())


def b64(text, charset="utf-8"):
    return base64.urlsafe_b64encode(text.encode(charset)).decode()


def message(mid, sender, subject="Hello", labels=(), snippet="hi", when=1766300000000, payload=None):
    headers = [{"name": "From", "value": sender}, {"name": "Subject", "value": subject}]
    payload = payload or {"mimeType": "text/plain", "headers": headers, "body": {"data": b64("Body")}}
    payload.setdefault("headers", headers)
    return {"id": mid, "labelIds": list(labels), "snippet": snippet, "internalDate": str(when), "payload": payload}


ME = {"me@example.com"}


class Rules(unittest.TestCase):
    def rules(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write(text)
        self.addCleanup(os.unlink, f.name)
        return gd.load_rules(f.name)

    def refuses(self, text):
        with mock.patch.object(gd, "die", side_effect=SystemExit) as die, self.assertRaises(SystemExit):
            self.rules(text)
        return die.call_args[0][0]

    def summary(self, *messages):
        return gd.thread_summary({"id": "t1", "messages": list(messages)}, ME)

    def test_a_missing_file_has_no_rules(self):
        self.assertEqual(gd.load_rules("/nonexistent/archive-rules.jsonl"), [])

    def test_comments_and_blank_lines_are_skipped(self):
        rules = self.rules('# notifications\n\n{"from": "noreply@github\\\\.com", "note": "GitHub"}\n')
        self.assertEqual([(r["line"], r["note"]) for r in rules], [(3, "GitHub")])

    def test_refuses_bad_rules(self):
        self.assertIn("not a JSON object", self.refuses("from: x\n"))
        self.assertIn("needs 'from' and/or 'subject'", self.refuses('{"note": "nothing"}\n'))
        self.assertIn("bad subject pattern", self.refuses('{"subject": "("}\n'))

    def test_every_pattern_must_match(self):
        rules = self.rules('{"from": "@aws\\\\.example", "subject": "^Billing"}\n')
        hit = self.summary(message("m1", "AWS <no-reply@aws.example>", "billing alert"))
        miss = self.summary(message("m1", "AWS <no-reply@aws.example>", "Your account"))
        self.assertIsNotNone(gd.matching_rule(rules, hit))
        self.assertIsNone(gd.matching_rule(rules, miss))

    def test_a_thread_you_are_in_is_never_matched(self):
        rules = self.rules('{"from": "vendor"}\n')
        replied = self.summary(message("m1", "me@example.com"), message("m2", "vendor@x.example"))
        drafted = self.summary(message("m1", "vendor@x.example"), message("m2", "me@example.com", labels=["DRAFT"]))
        starred = self.summary(message("m1", "vendor@x.example", labels=["STARRED"]))
        for s in (replied, drafted, starred):
            self.assertIsNone(gd.matching_rule(rules, s))


class Summaries(unittest.TestCase):
    def test_a_draft_is_flagged_but_not_counted_as_the_last_message(self):
        s = gd.thread_summary({"id": "t1", "messages": [
            message("m1", "Vendor <v@x.example>", "Quote", labels=["UNREAD", "INBOX"]),
            message("m2", "me@example.com", "Re: Quote", labels=["DRAFT"]),
        ]}, ME)
        self.assertEqual((s["count"], s["from"], s["subject"]), (1, "Vendor <v@x.example>", "Quote"))
        self.assertEqual(gd.flags(s), "UD")

    def test_last_message_yours(self):
        s = gd.thread_summary({"id": "t1", "messages": [
            message("m1", "v@x.example"), message("m2", "Me <ME@example.com>")]}, ME)
        self.assertEqual(gd.flags(s), "ML")


class Reading(unittest.TestCase):
    def test_gmail_quote_wrapped_onto_two_lines_is_trimmed(self):
        text = "Thanks, done.\n\nOn Mon, 21 Dec 2026 at 10:00, Jason <\nme@example.com> wrote:\n> old\n> older"
        self.assertEqual(gd.strip_quotes(text), "Thanks, done.\n[quoted history trimmed]")

    def test_outlook_history_is_trimmed(self):
        for text in ("Yes.\n________________________________\nFrom: Jason\nSent: today",
                     "Yes.\n-----Original Message-----\nFrom: Jason",
                     "Yes.\nFrom: Jason <me@example.com>\nSent: Monday"):
            self.assertEqual(gd.strip_quotes(text), "Yes.\n[quoted history trimmed]")

    def test_a_forward_and_a_plain_reply_are_kept(self):
        forward = "FYI\n---------- Forwarded message ---------\nFrom: Vendor\nDate: today\nBody"
        self.assertEqual(gd.strip_quotes(forward), forward)
        self.assertEqual(gd.strip_quotes("Just text"), "Just text")

    def test_plain_text_is_preferred_and_html_is_the_fallback(self):
        both = {"mimeType": "multipart/alternative", "parts": [
            {"mimeType": "text/html", "body": {"data": b64("<p>html</p>")}},
            {"mimeType": "text/plain", "body": {"data": b64("plain\r\nline")}}]}
        html_only = {"mimeType": "text/html", "body": {"data": b64("<div>a&amp;b<br>c</div>")}}
        self.assertEqual(gd.body_text(both), "plain\nline")
        self.assertEqual(gd.body_text(html_only), "a&b\nc")

    def test_the_part_charset_is_honoured(self):
        part = {"mimeType": "text/plain", "body": {"data": b64("caf\u00e9", "latin-1")},
                "headers": [{"name": "Content-Type", "value": 'text/plain; charset="ISO-8859-1"'}]}
        self.assertEqual(gd.body_text(part), "caf\u00e9")


class InboxGmail:
    """Stands in for the Gmail API for inbox and archive: two Inbox threads."""

    def __init__(self):
        self.modified = []
        self.threads = {
            "t1": {"id": "t1", "messages": [message("m1", "GitHub <noreply@github.example>", "[repo] CI passed")]},
            "t2": {"id": "t2", "messages": [message("m2", "Vendor <v@x.example>", "Invoice", labels=["UNREAD"])]},
        }

    def __call__(self, method, path, token, body=None):
        if path == "/profile":
            return {"emailAddress": "me@example.com"}
        if path == "/settings/sendAs":
            return {"sendAs": []}
        if path.startswith("/threads?labelIds=INBOX"):
            return {"threads": [{"id": t} for t in self.threads]}
        if method == "POST" and path.endswith("/modify"):
            self.modified.append((path.split("/")[2], body))
            return {}
        if method == "GET" and path.startswith("/threads/"):
            return self.threads[path.split("/")[2].split("?")[0]]
        raise AssertionError(f"unexpected API call {method} {path}")


class Inbox(unittest.TestCase):
    def setUp(self):
        self.fake = InboxGmail()
        for name, value in (("api", self.fake), ("access_token", lambda: "token")):
            patcher = mock.patch.object(gd, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write('{"from": "noreply@github\\\\.example", "note": "CI"}\n')
        self.addCleanup(os.unlink, f.name)
        self.rules = f.name

    def run_inbox(self, apply_rules, matched_only=False):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            gd.cmd_inbox(argparse.Namespace(rules=self.rules, apply_rules=apply_rules, limit=300,
                                            days=None, query=None, matched_only=matched_only))
        return out.getvalue()

    def test_rule_matches_are_listed_apart_and_kept_without_apply(self):
        out = self.run_inbox(False)
        listed, matched = out.split("# 1 threads match")
        self.assertIn("t2\t", listed)
        self.assertNotIn("t1\t", listed)
        self.assertIn("t1\trule 1\tnoreply@github.example", matched)
        self.assertEqual(self.fake.modified, [])

    def test_apply_rules_archives_only_the_matches(self):
        self.assertIn("1 threads archived by rules", self.run_inbox(True))
        self.assertEqual(self.fake.modified, [("t1", {"removeLabelIds": ["INBOX"]})])

    def test_matched_only_lists_no_other_thread(self):
        out = self.run_inbox(False, matched_only=True)
        self.assertIn("# 1 threads match no rule (not listed)", out)
        self.assertNotIn("t2\t", out)

    def test_archive_and_undo(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            gd.cmd_archive(argparse.Namespace(thread=["t2"], undo=False))
            gd.cmd_archive(argparse.Namespace(thread=["t2"], undo=True))
        self.assertEqual([b for _, b in self.fake.modified],
                         [{"removeLabelIds": ["INBOX"]}, {"addLabelIds": ["INBOX"]}])
        self.assertIn("Restored to Inbox t2: Invoice", out.getvalue())


if __name__ == "__main__":
    unittest.main()
