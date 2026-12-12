"""What the project logs (LOGGING in superapp/settings.py)."""

import logging

from django.test import SimpleTestCase

from .test_storage import S3_PUBLIC, UPLOAD, settings_with, url_of


class LogLevelTests(SimpleTestCase):
    """The catch-all logger: INFO and up in production, DEBUG with DEBUG=true, LOG_LEVEL when set."""

    def level(self, **environment):
        return settings_with(**environment).LOGGING["loggers"][""]["level"]

    def test_info_in_production(self):
        self.assertEqual(self.level(), "INFO")
        self.assertEqual(self.level(LOG_LEVEL=""), "INFO")  # the sample env files' empty value

    def test_debug_in_development(self):
        self.assertEqual(self.level(DEBUG="true"), "DEBUG")

    def test_log_level_wins(self):
        self.assertEqual(self.level(LOG_LEVEL="DEBUG"), "DEBUG")
        self.assertEqual(self.level(DEBUG="true", LOG_LEVEL="WARNING"), "WARNING")


class SigningLogsTests(SimpleTestCase):
    """At DEBUG, boto3, botocore and urllib3 log what rebuilds a signed URL: warnings only, whatever LOG_LEVEL."""

    def test_signing_a_url_logs_nothing(self):
        settings = settings_with(**S3_PUBLIC)
        with self.assertNoLogs(level=logging.DEBUG):
            url_of(settings, "default", UPLOAD)

    def test_the_s3_libraries_log_warnings_only(self):
        for name in ["boto3", "botocore", "s3transfer", "urllib3"]:
            logger = logging.getLogger(name)
            self.assertEqual(logger.getEffectiveLevel(), logging.WARNING, name)
            self.assertTrue(logger.propagate, name)  # to the catch-all logger's handlers
