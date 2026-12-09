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

    def test_refuses_types_mail_clients_do_not_show(self):
        for name in ("notes.txt", "chart.svg"):
            with self.subTest(name=name):
                msg = self.refused(f'<img src="cid:{name}">', [self.write(name, "<svg/>")])
                self.assertIn("must be a PNG, JPEG, GIF or WebP", msg)

    def test_refuses_an_empty_or_fake_image(self):
        for data in (b"", b"not a png"):
            with self.subTest(data=data):
                msg = self.refused('<img src="cid:chart.png">', [self.image(data=data)])
                self.assertIn("is empty or is not really a PNG", msg)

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

    def test_refuses_when_the_stored_copy_rewrote_a_link(self):
        sent = self.raw('<p><a href="https://example.com/">x</a></p>')
        self.stub_store(sent.replace(b"https://example.com/", b"https://www.google.com/url?q=https://example.com/"))
        self.assertIn("redirects", self.refuses(gd.verify_stored, "token", "r1", sent))


if __name__ == "__main__":
    unittest.main()
