"""Database URL parsing, R2 storage options, private receipts and the R2 copy plan."""
import io
import os
from unittest import mock

from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from PIL import Image

import skillifly.settings as project_settings
from core.management.commands.copy_media_to_r2 import is_private, plan_copy
from core.models import ManualPayment
from core.testing_helpers import TempMediaMixin

parse = project_settings._database_from_url


class DatabaseUrlTests(SimpleTestCase):
    def test_neon_pooled_url(self):
        db = parse("postgresql://neondb_owner:p%40ss@ep-cool-1-pooler.eu-central-1.aws.neon.tech/neondb"
                   "?sslmode=require&channel_binding=require")
        self.assertEqual(db["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual((db["NAME"], db["USER"], db["PASSWORD"]), ("neondb", "neondb_owner", "p@ss"))
        self.assertEqual(db["HOST"], "ep-cool-1-pooler.eu-central-1.aws.neon.tech")
        self.assertEqual(db["OPTIONS"], {"sslmode": "require", "channel_binding": "require"})
        self.assertTrue(db["DISABLE_SERVER_SIDE_CURSORS"])
        self.assertTrue(db["CONN_HEALTH_CHECKS"])

    def test_remote_postgres_defaults_to_ssl(self):
        db = parse("postgres://u:p@db.example.com:5432/app")
        self.assertEqual(db["OPTIONS"], {"sslmode": "require"})
        self.assertEqual(db["PORT"], "5432")
        self.assertNotIn("DISABLE_SERVER_SIDE_CURSORS", db)

    def test_mysql_with_encoded_hash_in_password(self):
        db = parse("mysql://skillifly_user:%23secret%23@127.0.0.1:3306/skillifly")
        self.assertEqual(db["ENGINE"], "django.db.backends.mysql")
        self.assertEqual(db["PASSWORD"], "#secret#")
        self.assertEqual((db["HOST"], db["PORT"], db["NAME"]), ("127.0.0.1", "3306", "skillifly"))

    def test_unencoded_hash_is_refused_not_misread(self):
        # This is the shape of the old production value: '#' cuts the URL short.
        with self.assertRaises(ImproperlyConfigured):
            parse("mysql://skillifly_user:#secret#@127.0.0.1:3306/skillifly")

    def test_missing_database_name_is_refused(self):
        with self.assertRaises(ImproperlyConfigured):
            parse("postgresql://u:p@host.example.com")

    def test_sqlite_windows_path(self):
        db = parse("sqlite:///D:/tmp/rehearsal.sqlite3")
        self.assertEqual(db, {"ENGINE": "django.db.backends.sqlite3", "NAME": "D:/tmp/rehearsal.sqlite3"})

    def test_unknown_scheme_is_refused(self):
        with self.assertRaises(ImproperlyConfigured):
            parse("oracle://u:p@h/db")


class R2OptionsTests(SimpleTestCase):
    def setUp(self):
        patcher = mock.patch.multiple(project_settings, R2_ACCOUNT_ID="acc123", R2_ACCESS_KEY_ID="key",
                                      R2_SECRET_ACCESS_KEY="secret", R2_MEDIA_DOMAIN="media.example.com")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_public_bucket_urls_are_plain_links_on_the_media_domain(self):
        from storages.backends.s3 import S3Storage
        opts = project_settings._r2_options("pub", public=True)
        self.assertEqual(opts["endpoint_url"], "https://acc123.r2.cloudflarestorage.com")
        self.assertFalse(opts["file_overwrite"])
        url = S3Storage(**opts).url("profile_pics/عربي.jpg")
        self.assertTrue(url.startswith("https://media.example.com/profile_pics/"))
        self.assertNotIn("Signature", url)

    def test_private_bucket_urls_are_signed_and_expire(self):
        from storages.backends.s3 import S3Storage
        opts = project_settings._r2_options("priv", public=False)
        url = S3Storage(**opts).url("receipts/r.png")
        self.assertIn("acc123.r2.cloudflarestorage.com", url)
        self.assertIn("X-Amz-Signature=", url)
        self.assertIn("X-Amz-Expires=3600", url)
        self.assertNotIn("media.example.com", url)


class CopyPlanTests(SimpleTestCase):
    def test_receipts_go_to_the_private_bucket(self):
        self.assertTrue(is_private("receipts/a.png"))
        self.assertFalse(is_private("projects/receipts/a.png"))
        self.assertFalse(is_private("profile_pics/a.png"))

    def test_plan_uploads_new_skips_same_and_never_overwrites_different(self):
        local = {"projects/a.jpg": 10, "projects/b.jpg": 20, "projects/c.jpg": 30, "receipts/r.png": 5,
                 "themes/Untitled_design_1.jpg": 1, "themes/Untitled_Design_1.jpg": 2}
        remote_public = {"projects/a.jpg": 10, "projects/b.jpg": 99, "receipts/r.png": 5}
        remote_private = {}
        to_upload, same, conflicts = plan_copy(local, remote_public, remote_private)
        self.assertEqual(same, ["projects/a.jpg"])
        self.assertEqual(conflicts, [("projects/b.jpg", 20, 99)])
        # The receipt is looked up in the private bucket, so it still needs uploading there;
        # names that differ only by case are separate files.
        self.assertEqual(sorted(to_upload), ["projects/c.jpg", "receipts/r.png",
                                             "themes/Untitled_Design_1.jpg", "themes/Untitled_design_1.jpg"])


class PrivateReceiptStorageTests(TempMediaMixin, TestCase):
    def test_receipts_use_the_private_storage(self):
        from django.core.files.storage import storages
        field = ManualPayment._meta.get_field("receipt_image")
        self.assertIs(field.storage, storages["private"])

    def test_local_mode_keeps_receipts_in_the_media_folder(self):
        from django.core.files.storage import storages
        name = storages["private"].save("receipts/x.png", ContentFile(b"png"))
        self.assertTrue(os.path.isfile(os.path.join(self._media_dir, *name.split("/"))))
        self.assertTrue(storages["private"].url(name).startswith("/media/receipts/"))


class ImageThumbStorageModeTests(TempMediaMixin, TestCase):
    def setUp(self):
        os.makedirs(os.path.join(self._media_dir, "projects"), exist_ok=True)
        buf = io.BytesIO()
        Image.new("RGB", (400, 300), "red").save(buf, "JPEG")
        with open(os.path.join(self._media_dir, "projects", "big.jpg"), "wb") as f:
            f.write(buf.getvalue())

    def test_local_mode_streams_the_thumbnail(self):
        resp = self.client.get(reverse("image_thumb", args=["projects/big.jpg", 100]))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("immutable", resp["Cache-Control"])
        resp.close()

    @override_settings(MEDIA_STORAGE="r2")
    def test_r2_mode_redirects_to_the_stored_thumbnail(self):
        resp = self.client.get(reverse("image_thumb", args=["projects/big.jpg", 100]))
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp["Location"].endswith("/_thumbs/100/projects/big.jpg"))
        self.assertTrue(os.path.isfile(os.path.join(self._media_dir, "_thumbs", "100", "projects", "big.jpg")))
        # Second request is answered from memory without asking storage again.
        from django.core.files.storage import default_storage
        with mock.patch.object(type(default_storage._wrapped), "exists", side_effect=AssertionError("asked storage")):
            resp = self.client.get(reverse("image_thumb", args=["projects/big.jpg", 100]))
        self.assertEqual(resp.status_code, 302)

    def tearDown(self):
        from django.core.cache import cache
        cache.clear()
