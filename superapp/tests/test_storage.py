"""Where files are stored and served from (STORAGES in superapp/settings.py): static files are public, every other
stored file is private."""

import importlib.util
import os
import tempfile
from pathlib import Path
from unittest import mock

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import SimpleTestCase, override_settings
from django.utils.csp import CSP
from django.utils.module_loading import import_string

PROJECT = Path(__file__).resolve().parent.parent
S3_PUBLIC = {
    "S3_PUBLIC_ACCESS_KEY": "public-access",
    "S3_PUBLIC_SECRET_KEY": "public-secret",
    "S3_PUBLIC_BUCKET_NAME": "assets",
    "S3_PUBLIC_ENDPOINT_URL": "https://objects.example.com",
}
S3_PRIVATE = {
    "S3_PRIVATE_ACCESS_KEY": "private-access",
    "S3_PRIVATE_SECRET_KEY": "private-secret",
    "S3_PRIVATE_BUCKET_NAME": "uploads",
    "S3_PRIVATE_ENDPOINT_URL": "https://vault.example.com",
}
CDN = {"S3_PUBLIC_CUSTOM_DOMAIN": "cdn.example.com"}
AWS_PUBLIC = {**S3_PUBLIC, "S3_PUBLIC_ENDPOINT_URL": "", "S3_PUBLIC_REGION_NAME": "eu-central-1"}
AWS_PRIVATE = {**S3_PRIVATE, "S3_PRIVATE_ENDPOINT_URL": "", "S3_PRIVATE_REGION_NAME": "eu-west-3"}
UPLOAD = "contracts/signed.pdf"


def _module_from(file_name, module_name):
    spec = importlib.util.spec_from_file_location(f"superapp.{module_name}", PROJECT / file_name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def settings_with(**environment):
    """superapp/settings.py run again with only these environment variables, as a module of its own."""
    with mock.patch.dict(os.environ, environment, clear=True):
        return _module_from("settings.py", "settings_under_test")


def urls_with(*, debug):
    """superapp/urls.py imported again as in production (debug=False) or in local development."""
    with override_settings(DEBUG=debug):
        return _module_from("urls.py", "urls_under_test")


def url_of(settings, alias, name):
    """The address settings.STORAGES[alias] gives a file: the storage built here, without the machine's AWS
    configuration (signing needs no network)."""
    storage = settings.STORAGES[alias]
    no_aws_config = {"AWS_CONFIG_FILE": os.devnull, "AWS_SHARED_CREDENTIALS_FILE": os.devnull}
    with mock.patch.dict(os.environ, no_aws_config, clear=True):
        return import_string(storage["BACKEND"])(**storage.get("OPTIONS", {})).url(name)


class LocalDiskTests(SimpleTestCase):
    """Without S3: static files in STATIC_ROOT, served by whitenoise; uploads in MEDIA_ROOT, behind signed links
    (test_media.py)."""

    def test_uploads_go_to_media_root_outside_the_static_files(self):
        settings = settings_with()
        self.assertEqual(settings.STORAGES["default"]["BACKEND"], "superapp.media.SignedFileSystemStorage")
        self.assertEqual(settings.STORAGES["staticfiles"]["BACKEND"], "whitenoise.storage.CompressedStaticFilesStorage")
        media_root = Path(settings.MEDIA_ROOT)
        for static_folder in [settings.STATIC_ROOT, *settings.STATICFILES_DIRS]:
            self.assertFalse(media_root.is_relative_to(static_folder), static_folder)

    def test_the_static_files_never_serve_an_upload(self):
        media_root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(override_settings(MEDIA_ROOT=media_root, STORAGES=settings_with().STORAGES))
        name = default_storage.save(UPLOAD, ContentFile(b"%PDF-1.7"))
        for debug in [False, True]:
            with override_settings(ROOT_URLCONF=urls_with(debug=debug)):
                self.assertEqual(self.client.get(f"/static/{name}").status_code, 404, debug)


class S3MediaTests(SimpleTestCase):
    """On S3: media private with signed URLs, in S3_PRIVATE when set; public only with S3_MEDIA_PUBLIC=true."""

    def assertSigned(self, url, address):
        self.assertTrue(url.startswith(f"{address}{UPLOAD}?"), url)
        self.assertIn("X-Amz-Signature=", url)
        self.assertIn("X-Amz-Expires=3600", url)

    def test_private_in_the_public_bucket_without_a_private_one(self):
        settings = settings_with(**S3_PUBLIC, **CDN)
        media = settings.STORAGES["default"]["OPTIONS"]
        self.assertEqual((media["bucket_name"], media["default_acl"]), ("assets", "private"))
        self.assertEqual(media["object_parameters"], {"CacheControl": "private, max-age=3600"})
        # On the endpoint, not the custom domain: it couldn't sign.
        self.assertSigned(url_of(settings, "default", UPLOAD), "https://objects.example.com/assets/")

    def test_in_the_private_bucket_when_set(self):
        settings = settings_with(**S3_PUBLIC, **S3_PRIVATE)
        self.assertIsNone(settings.STORAGES["default"]["OPTIONS"]["default_acl"])  # no ACL header in a private bucket
        self.assertSigned(url_of(settings, "default", UPLOAD), "https://vault.example.com/uploads/")
        self.assertEqual(settings.STORAGES["staticfiles"]["OPTIONS"]["bucket_name"], "assets")

    def test_private_bucket_without_a_public_one(self):
        settings = settings_with(**S3_PRIVATE)
        self.assertSigned(url_of(settings, "default", UPLOAD), "https://vault.example.com/uploads/")
        self.assertEqual(settings.STORAGES["staticfiles"]["BACKEND"], "whitenoise.storage.CompressedStaticFilesStorage")

    def test_public_only_when_asked(self):
        settings = settings_with(**S3_PUBLIC, **S3_PRIVATE, **CDN, S3_MEDIA_PUBLIC="true")
        media = settings.STORAGES["default"]["OPTIONS"]
        self.assertEqual((media["bucket_name"], media["default_acl"]), ("assets", "public-read"))
        self.assertEqual(media["object_parameters"], {"CacheControl": "public, max-age=3600"})
        self.assertEqual(url_of(settings, "default", UPLOAD), f"https://cdn.example.com/{UPLOAD}")

    def test_the_old_setting_no_longer_makes_media_public(self):
        """Every .env made from the old .env.example has S3_MEDIA_SIGNED_URLS=false."""
        settings = settings_with(**S3_PUBLIC, S3_MEDIA_SIGNED_URLS="false")
        self.assertSigned(url_of(settings, "default", UPLOAD), "https://objects.example.com/assets/")

    def test_the_legacy_aws_variables_still_name_the_public_bucket(self):
        settings = settings_with(
            AWS_ACCESS_KEY_ID="public-access", AWS_SECRET_ACCESS_KEY="public-secret", AWS_STORAGE_BUCKET_NAME="old"
        )
        self.assertSigned(url_of(settings, "default", UPLOAD), "https://s3.amazonaws.com/old/")

    def test_storages_other_packages_create_store_like_media(self):
        """django-storages reads the global AWS_* settings for every option a storage isn't given."""
        settings = settings_with(**S3_PUBLIC, **S3_PRIVATE)
        self.assertEqual(
            (settings.AWS_STORAGE_BUCKET_NAME, settings.AWS_DEFAULT_ACL, settings.AWS_QUERYSTRING_AUTH),
            ("uploads", None, True),
        )
        public = settings_with(**S3_PUBLIC, S3_MEDIA_PUBLIC="true")
        self.assertEqual((public.AWS_DEFAULT_ACL, public.AWS_QUERYSTRING_AUTH), ("public-read", False))

    def test_signed_for_the_bucket_region(self):
        settings = settings_with(**AWS_PRIVATE)
        url = url_of(settings, "default", UPLOAD)
        self.assertSigned(url, "https://s3.eu-west-3.amazonaws.com/uploads/")
        self.assertIn("%2Feu-west-3%2Fs3%2F", url)  # the signature's scope
        self.assertEqual(settings.AWS_S3_REGION_NAME, "eu-west-3")

    def test_static_files_stay_public(self):
        settings = settings_with(**S3_PUBLIC, **S3_PRIVATE, **CDN)
        static = settings.STORAGES["staticfiles"]["OPTIONS"]
        self.assertEqual((static["default_acl"], static["querystring_auth"]), ("public-read", False))
        self.assertEqual(
            url_of(settings, "staticfiles", "admin/css/base.css"), "https://cdn.example.com/static/admin/css/base.css"
        )

    def test_debug_serves_static_files_from_the_site(self):
        settings = settings_with(**S3_PUBLIC, DEBUG="true")
        self.assertEqual(settings.STORAGES["staticfiles"]["BACKEND"], "whitenoise.storage.CompressedStaticFilesStorage")
        self.assertSigned(url_of(settings, "default", UPLOAD), "https://objects.example.com/assets/")


def allows(sources, url):
    """Whether a CSP source list lets the browser load url from S3 (sources with a path: a prefix of it)."""
    return any(url.startswith(source) for source in sources if source.startswith("https://"))


class ContentSecurityPolicyTests(SimpleTestCase):
    """Scripts, styles and fonts load only from the site and the static files: never from where media is."""

    ON_S3 = {
        "public bucket": S3_PUBLIC,
        "public bucket, virtual-hosted": {**S3_PUBLIC, "S3_PUBLIC_ADDRESSING_STYLE": "virtual"},
        "public bucket, custom domain": {**S3_PUBLIC, **CDN},
        "private bucket": {**S3_PUBLIC, **S3_PRIVATE, **CDN},
        "public media": {**S3_PUBLIC, "S3_MEDIA_PUBLIC": "true"},
        "public media, custom domain": {**S3_PUBLIC, **CDN, "S3_MEDIA_PUBLIC": "true"},
        "AWS, a region": {**AWS_PUBLIC, **AWS_PRIVATE},
        "AWS, a region, virtual-hosted": {**AWS_PUBLIC, "S3_PUBLIC_ADDRESSING_STYLE": "virtual"},
        "AWS, us-east-1": {**AWS_PUBLIC, "S3_PUBLIC_REGION_NAME": "us-east-1"},
    }

    def test_media_is_no_source_of_scripts_styles_or_fonts(self):
        for name, environment in self.ON_S3.items():
            with self.subTest(name):
                settings = settings_with(**environment)
                policy = settings.SECURE_CSP
                upload = url_of(settings, "default", "uploads/payload.js")
                static = url_of(settings, "staticfiles", "admin/js/admin.js")
                for directive in ["script-src", "style-src", "font-src"]:
                    self.assertFalse(allows(policy[directive], upload), (directive, upload, policy[directive]))
                    self.assertTrue(allows(policy[directive], static), (directive, static, policy[directive]))
                self.assertTrue(allows(policy["img-src"], upload), (upload, policy["img-src"]))

    def test_static_files_are_under_their_own_prefix(self):
        settings = settings_with(**S3_PUBLIC)
        self.assertEqual(settings.SECURE_CSP["script-src"][2:], ["https://objects.example.com/assets/static/"])
        self.assertEqual(
            url_of(settings, "staticfiles", "admin/js/admin.js"),
            "https://objects.example.com/assets/static/admin/js/admin.js",
        )

    def test_only_the_site_without_s3(self):
        policy = settings_with().SECURE_CSP
        self.assertEqual(policy["script-src"], [CSP.SELF, CSP.NONCE])
        self.assertEqual(policy["img-src"], [CSP.SELF, "data:"])
