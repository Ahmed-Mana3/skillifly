"""Storage selection for uploads that must never be public.

Payment receipts use the "private" entry of settings.STORAGES: the local media folder in
development (MEDIA_STORAGE=local), and a private Cloudflare R2 bucket in production
(MEDIA_STORAGE=r2), where `.url` returns a signed link that expires after an hour.
"""
from django.core.files.storage import storages


def private_storage():
    # A callable (not the storage object) so migrations record the function, not a backend,
    # and the backend follows settings at runtime.
    return storages["private"]
