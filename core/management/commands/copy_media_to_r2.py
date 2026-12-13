"""Copy the local media folder into the Cloudflare R2 buckets, then check every file arrived.

    python manage.py copy_media_to_r2 --dry-run     # what would be uploaded, touches nothing
    python manage.py copy_media_to_r2               # upload new files, then verify
    python manage.py copy_media_to_r2 --verify-only # just compare R2 with the local folder

Payment receipts (receipts/...) go to the private bucket, everything else to the public one,
under exactly the same path, so the file names stored in the database keep working.

Safe to run as often as needed: it never overwrites or deletes anything in R2 and never
changes the local folder. A file already in R2 with the same size is skipped; one with a
different size is reported as a conflict and left alone. Works with MEDIA_STORAGE=local, so
the buckets can be filled while the site still serves files from this server.
"""
import mimetypes
import os
from concurrent.futures import ThreadPoolExecutor, as_completed

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

PRIVATE_PREFIXES = ("receipts/",)


def local_files(root):
    """{relative/posix/path: size} for every file under root."""
    out = {}
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            out[rel] = os.path.getsize(full)
    return out


def is_private(rel):
    return rel.startswith(PRIVATE_PREFIXES)


def plan_copy(local, remote_public, remote_private):
    """Split local files into (to_upload, already_there, conflicts). Pure, for tests."""
    to_upload, same, conflicts = [], [], []
    for rel, size in sorted(local.items()):
        remote = remote_private if is_private(rel) else remote_public
        if rel not in remote:
            to_upload.append(rel)
        elif remote[rel] == size:
            same.append(rel)
        else:
            conflicts.append((rel, size, remote[rel]))
    return to_upload, same, conflicts


class Command(BaseCommand):
    help = "Copy MEDIA_ROOT into the R2 buckets (never overwrites or deletes) and verify."

    def add_arguments(self, parser):
        parser.add_argument("--source", default=settings.MEDIA_ROOT, help="Media folder (default MEDIA_ROOT)")
        parser.add_argument("--dry-run", action="store_true", help="Only report what would be uploaded")
        parser.add_argument("--verify-only", action="store_true", help="Only compare R2 with the local folder")
        parser.add_argument("--workers", type=int, default=8)

    def handle(self, *args, **opts):
        if not settings.R2_PUBLIC_OPTIONS or not settings.R2_PRIVATE_OPTIONS:
            raise CommandError("R2 is not configured: set the R2_* variables in .env (see .env.example)")
        source = os.path.abspath(opts["source"])
        if not os.path.isdir(source):
            raise CommandError(f"Media folder not found: {source}")

        from storages.backends.s3 import S3Storage

        public = S3Storage(**settings.R2_PUBLIC_OPTIONS)
        private = S3Storage(**settings.R2_PRIVATE_OPTIONS)
        client = public.connection.meta.client  # thread-safe; same credentials/endpoint for both buckets
        cache_control = settings.R2_PUBLIC_OPTIONS.get("object_parameters", {}).get("CacheControl")

        local = local_files(source)
        self.stdout.write(f"Local: {len(local)} files, {sum(local.values()):,} bytes in {source}")
        self.stdout.write(f"  public bucket : {public.bucket_name}")
        self.stdout.write(f"  private bucket: {private.bucket_name} (receipts)")

        to_upload, same, conflicts = plan_copy(local, self._list(client, public.bucket_name),
                                               self._list(client, private.bucket_name))
        self.stdout.write(f"Already in R2: {len(same)}   to upload: {len(to_upload)}   conflicts: {len(conflicts)}")
        for rel, lsize, rsize in conflicts[:20]:
            self.stdout.write(self.style.WARNING(f"  CONFLICT (left alone) {rel}: local {lsize} bytes, R2 {rsize} bytes"))

        if opts["dry_run"]:
            for rel in to_upload[:20]:
                self.stdout.write(f"  would upload {rel}")
            self.stdout.write("Dry run: nothing was uploaded.")
            return
        if opts["verify_only"]:
            return self._finish(to_upload, conflicts)

        def upload(rel):
            bucket = private.bucket_name if is_private(rel) else public.bucket_name
            extra = {"ContentType": mimetypes.guess_type(rel)[0] or "application/octet-stream"}
            if not is_private(rel) and cache_control:
                extra["CacheControl"] = cache_control
            client.upload_file(os.path.join(source, *rel.split("/")), bucket, rel, ExtraArgs=extra)
            return rel

        failed = []
        with ThreadPoolExecutor(max_workers=opts["workers"]) as pool:
            futures = {pool.submit(upload, rel): rel for rel in to_upload}
            for i, fut in enumerate(as_completed(futures), 1):
                try:
                    fut.result()
                except Exception as exc:  # keep going; reported below and caught by the verify pass
                    failed.append(futures[fut])
                    self.stderr.write(f"  FAILED {futures[fut]}: {exc}")
                if i % 100 == 0 or i == len(futures):
                    self.stdout.write(f"  uploaded {i}/{len(futures)}")

        # Verify from scratch: list both buckets again and compare every file.
        missing, _same, conflicts = plan_copy(local, self._list(client, public.bucket_name),
                                              self._list(client, private.bucket_name))
        self.stdout.write(f"Failed uploads: {len(failed)}")
        return self._finish(missing, conflicts)

    def _list(self, client, bucket):
        found = {}
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
            for obj in page.get("Contents", []):
                found[obj["Key"]] = obj["Size"]
        return found

    def _finish(self, missing, conflicts):
        """Compare result: succeed only if every local file is in R2 with the same size."""
        self.stdout.write(f"Verify: missing in R2: {len(missing)}   conflicts: {len(conflicts)}")
        for rel in missing[:20]:
            self.stdout.write(self.style.ERROR(f"  missing {rel}"))
        if missing or conflicts:
            raise CommandError("R2 does not match the local media folder yet (see above)")
        self.stdout.write(self.style.SUCCESS("OK: every local file is in R2 with the same size"))
