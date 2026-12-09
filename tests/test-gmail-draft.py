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
import tempfile
import unittest
from email import policy
from email.parser import BytesParser

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_loader = importlib.machinery.SourceFileLoader("gmail_draft", os.path.join(REPO_ROOT, "gmail-draft"))
gd = importlib.util.module_from_spec(importlib.util.spec_from_loader("gmail_draft", _loader))
_loader.exec_module(gd)

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


class InlineImages(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, data):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)
        return path

    def args(self, html=None, inline=None, attach=None):
        return argparse.Namespace(
            to=["a@example.com"], cc=None, bcc=None, subject="Test",
            body_file=self.write("body.txt", "Plain body\n"),
            html_file=self.write("body.html", html) if html is not None else None,
            attach=attach, inline=inline, no_signature=True, reply_to=None,
        )

    def build(self, *a, **kw):
        msg, _ = gd.build_message(self.args(*a, **kw), None)
        return BytesParser(policy=policy.default).parsebytes(gd.serialise(msg))

    def refused(self, *a, **kw):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            gd.build_message(self.args(*a, **kw), None)
        return err.getvalue()

    def test_image_is_related_to_the_html_part_and_shown_inline(self):
        chart = self.write("chart.png", PNG)
        parsed = self.build('<p>Hi</p><img src="cid:chart.png">', [chart])
        types = [p.get_content_type() for p in parsed.walk()]
        self.assertEqual(types, ["multipart/alternative", "text/plain", "multipart/related", "text/html", "image/png"])
        image = [p for p in parsed.walk() if p.get_content_type() == "image/png"][0]
        self.assertEqual(image["Content-ID"], "<chart.png>")
        self.assertEqual(image.get_content_disposition(), "inline")
        self.assertEqual(image.get_content(), PNG)
        self.assertEqual([p for p in parsed.iter_attachments()], [])

    def test_inline_and_attachment_together(self):
        chart = self.write("chart.png", PNG)
        report = self.write("report.pdf", b"%PDF-1.4")
        parsed = self.build('<img src="cid:chart.png">', [chart], [report])
        self.assertEqual([p["Content-ID"] for p in parsed.walk() if p["Content-ID"]], ["<chart.png>"])
        self.assertEqual([p.get_filename() for p in parsed.iter_attachments()], ["report.pdf"])

    def test_without_inline_the_message_is_unchanged(self):
        parsed = self.build("<p>Hi</p>")
        types = [p.get_content_type() for p in parsed.walk()]
        self.assertEqual(types, ["multipart/alternative", "text/plain", "text/html"])

    def test_a_commented_out_cid_is_not_a_reference(self):
        parsed = self.build('<p>Hi</p><!-- <img src="cid:old.png"> -->')
        self.assertEqual([p.get_content_type() for p in parsed.walk()],
                         ["multipart/alternative", "text/plain", "text/html"])

    def test_an_entity_encoded_cid_matches_its_file(self):
        parsed = self.build('<img src="cid:chart&#46;png">', [self.write("chart.png", PNG)])
        self.assertEqual([p["Content-ID"] for p in parsed.walk() if p["Content-ID"]], ["<chart.png>"])

    def test_refuses_inline_without_html(self):
        self.assertIn("needs --html-file", self.refused(inline=[self.write("chart.png", PNG)]))

    def test_refuses_an_image_the_html_never_shows(self):
        msg = self.refused("<p>no image</p>", [self.write("chart.png", PNG)])
        self.assertIn("chart.png is not shown in the HTML", msg)

    def test_refuses_a_cid_with_no_image_behind_it(self):
        msg = self.refused('<img src="cid:chart.png"><img src="cid:other.png">', [self.write("chart.png", PNG)])
        self.assertIn("cid:other.png", msg)

    def test_refuses_a_non_image(self):
        msg = self.refused('<img src="cid:notes.txt">', [self.write("notes.txt", "x")])
        self.assertIn("is not an image", msg)

    def test_refuses_a_name_that_needs_url_encoding(self):
        msg = self.refused('<img src="cid:my chart.png">', [self.write("my chart.png", PNG)])
        self.assertIn("may contain only", msg)

    def test_refuses_two_images_with_one_name(self):
        os.mkdir(os.path.join(self.tmp.name, "b"))
        first = self.write("chart.png", PNG)
        second = self.write(os.path.join("b", "chart.png"), PNG)
        self.assertIn("two --inline files", self.refused('<img src="cid:chart.png">', [first, second]))


class VerifyStored(unittest.TestCase):
    def raw(self, html, images=()):
        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        tmp = tmp_dir.name
        paths = []
        for name in images:
            paths.append(os.path.join(tmp, name))
            with open(paths[-1], "wb") as f:
                f.write(PNG)
        body = os.path.join(tmp, "body.txt")
        page = os.path.join(tmp, "body.html")
        with open(body, "w") as f:
            f.write("Plain\n")
        with open(page, "w") as f:
            f.write(html)
        args = argparse.Namespace(to=["a@example.com"], cc=None, bcc=None, subject="T", body_file=body,
                                  html_file=page, attach=None, inline=paths, no_signature=True, reply_to=None)
        return gd.serialise(gd.build_message(args, None)[0])

    def stub_store(self, stored):
        original = gd.api
        gd.api = lambda method, path, token, body=None: {"message": {"raw": base64.urlsafe_b64encode(stored).decode()}}
        self.addCleanup(setattr, gd, "api", original)

    def test_passes_when_the_stored_copy_kept_its_images(self):
        sent = self.raw('<img src="cid:chart.png">', ["chart.png"])
        self.stub_store(sent)
        gd.verify_stored("token", "r1", sent)

    def test_refuses_when_the_stored_copy_lost_an_image(self):
        sent = self.raw('<img src="cid:chart.png">', ["chart.png"])
        self.stub_store(self.raw("<p>no image</p>"))
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            gd.verify_stored("token", "r1", sent)
        self.assertIn("without inline image(s) chart.png", err.getvalue())


if __name__ == "__main__":
    unittest.main()
