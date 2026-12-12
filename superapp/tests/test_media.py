"""Media on local disk (superapp/media.py): signed links that expire, answered so no upload runs as active content."""

import os
import tempfile
import time
from pathlib import Path
from unittest import mock
from urllib.parse import quote, urlencode

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import SimpleTestCase, override_settings

from superapp import media

from .test_storage import settings_with, urls_with

POLICY = "default-src 'none'; frame-ancestors 'self'; sandbox"


def link(name, signature):
    return f"/media/{quote(name, safe='')}?{urlencode({'signature': signature})}"


def signature_of(name):
    return media.signer().sign(name).removeprefix(f"{name}:")


class SignedMediaTests(SimpleTestCase):
    def setUp(self):
        self.media_root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(override_settings(MEDIA_ROOT=self.media_root, STORAGES=settings_with().STORAGES))

    def upload(self, name, content=b"content"):
        return default_storage.save(name, ContentFile(content))

    def get(self, url):
        response = self.client.get(url)
        if response.status_code == 200:
            response.content_bytes = b"".join(response.streaming_content)
        return response

    def test_a_signed_link_serves_the_file_in_production_and_development(self):
        name = self.upload("contracts/signed.pdf", b"%PDF-1.7")
        self.assertIn("?signature=", default_storage.url(name))
        for debug in [False, True]:
            with self.subTest(debug=debug), override_settings(ROOT_URLCONF=urls_with(debug=debug)):
                self.assertEqual(self.get(default_storage.url(name)).content_bytes, b"%PDF-1.7")
                self.assertEqual(self.get(f"/media/{name}").status_code, 404)

    def test_a_link_works_for_an_hour(self):
        name = self.upload("contracts/signed.pdf")
        with mock.patch("time.time", return_value=time.time() - 3500):
            recent = default_storage.url(name)
        with mock.patch("time.time", return_value=time.time() - 3700):
            expired = default_storage.url(name)
        self.assertEqual(self.get(recent).status_code, 200)
        self.assertEqual(self.get(expired).status_code, 404)

    def test_a_changed_or_borrowed_signature_is_404(self):
        name = self.upload("contracts/signed.pdf")
        other = self.upload("contracts/other.pdf")
        signature = signature_of(name)
        changed = signature[:-1] + ("A" if signature[-1] != "A" else "B")
        for url in [
            link(name, changed),
            link(name, ""),
            link(name, signature_of(other)),
            link(name, signature.split(":")[1]),
            f"/media/{name}",
        ]:
            self.assertEqual(self.get(url).status_code, 404, url)

    def test_nothing_outside_media_root_is_served_even_when_signed(self):
        outside = Path(self.enterContext(tempfile.TemporaryDirectory())) / "secret.txt"
        outside.write_text("secret")
        for name in [os.path.relpath(outside, self.media_root), str(outside), "/etc/hosts"]:
            self.assertEqual(self.get(link(name, signature_of(name))).status_code, 404, name)

    def test_a_missing_file_is_404(self):
        self.assertEqual(self.get(link("gone.pdf", signature_of("gone.pdf"))).status_code, 404)

    def test_raster_images_show_inline(self):
        for extension, content_type in [
            ("png", "image/png"),
            ("JPG", "image/jpeg"),
            ("jpeg", "image/jpeg"),
            ("gif", "image/gif"),
            ("webp", "image/webp"),
        ]:
            response = self.get(default_storage.url(self.upload(f"files/photo.{extension}")))
            self.assertEqual(response["Content-Type"], content_type, extension)
            self.assertTrue(response["Content-Disposition"].startswith("inline;"), extension)

    def test_everything_else_downloads_as_bytes(self):
        for extension in ["pdf", "svg", "html", "htm", "xhtml", "js", "css", "txt", "xml", "json", ""]:
            name = self.upload(f"files/payload.{extension}".rstrip("."), b"<script>alert(1)</script>")
            response = self.get(default_storage.url(name))
            self.assertEqual(response["Content-Type"], "application/octet-stream", extension)
            self.assertTrue(response["Content-Disposition"].startswith("attachment;"), extension)

    def test_no_upload_runs_as_active_content(self):
        for name in ["files/drawing.svg", "files/photo.png"]:
            response = self.get(default_storage.url(self.upload(name)))
            self.assertEqual(response["X-Content-Type-Options"], "nosniff", name)
            self.assertEqual(response["Content-Security-Policy"], POLICY, name)
            self.assertEqual(response["Cache-Control"], "private, max-age=3600", name)
