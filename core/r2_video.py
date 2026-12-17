"""Uploaded portfolio videos in the private R2 bucket (``settings.R2_VIDEO_BUCKET``).

One bucket for everyone; each user's files live under ``u/<user id>/``. Video bytes never pass
through Django: the browser PUTs the file in parts with signed links, and visitors stream it
with signed links. The bucket has no public address, so a video stops playing when we stop
signing links for it (plan ended) and r2.dev's rate limit never applies.

The links are signed here rather than with boto3: a portfolio page signs one per video, and
building a boto3 client costs a lot of CPU on a cold Vercel function. boto3 is only loaded for
the calls that really talk to R2 (start / finish / delete an upload).
"""

import hashlib
import hmac
import logging
import math
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from urllib.parse import quote, urlsplit

from django.conf import settings

logger = logging.getLogger('core')

MB = 1024 * 1024
# R2 accepts at most 10,000 parts, all the same size except the last, 5 MB minimum.
# Small parts lose less on a dropped connection.
MIN_PART_BYTES = 8 * MB
MAX_PARTS = 500
UPLOAD_LINK_SECONDS = 24 * 3600

# Playback links are signed as of the start of a 12-hour slot, so every page view in the slot gets
# the same link and the visitor's browser cache keeps working. Valid 12 to 24 hours.
PLAY_SLOT_HOURS = 12
PLAY_LINK_SECONDS = 24 * 3600


class R2VideoError(Exception):
    """R2 refused the request or could not be reached."""


def is_configured():
    return bool(settings.R2_VIDEO_BUCKET and settings.R2_ACCOUNT_ID
                and settings.R2_ACCESS_KEY_ID and settings.R2_SECRET_ACCESS_KEY)


def new_key(user_id):
    """(uid, object key). The random part keeps names unguessable."""
    token = uuid.uuid4().hex
    return f'r2-{token}', f'u/{user_id}/{token}.mp4'


def part_size_for(size_bytes):
    return max(MIN_PART_BYTES, math.ceil(size_bytes / MAX_PARTS / MB) * MB)


# ── Signed links (AWS Signature V4, query string) ───────────────────────────

def _hmac(key, text):
    return hmac.new(key, text.encode(), hashlib.sha256).digest()


def sign_url(method, key, expires, params=None, at=None):
    """A link that allows exactly one method on one object until ``at + expires``."""
    at = at or datetime.now(timezone.utc)
    stamp, day = at.strftime('%Y%m%dT%H%M%SZ'), at.strftime('%Y%m%d')
    scope = f'{day}/auto/s3/aws4_request'
    base = urlsplit(settings.R2_ENDPOINT_URL)
    path = quote(f'/{settings.R2_VIDEO_BUCKET}/{key}', safe='/~')
    query = {
        **(params or {}),
        'X-Amz-Algorithm': 'AWS4-HMAC-SHA256',
        'X-Amz-Credential': f'{settings.R2_ACCESS_KEY_ID}/{scope}',
        'X-Amz-Date': stamp,
        'X-Amz-Expires': str(expires),
        'X-Amz-SignedHeaders': 'host',
    }
    query_string = '&'.join(f'{quote(k, safe="~")}={quote(str(v), safe="~")}' for k, v in sorted(query.items()))
    canonical = '\n'.join([method, path, query_string, f'host:{base.netloc}', '', 'host', 'UNSIGNED-PAYLOAD'])
    to_sign = '\n'.join(['AWS4-HMAC-SHA256', stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    signing_key = _hmac(_hmac(_hmac(_hmac(f'AWS4{settings.R2_SECRET_ACCESS_KEY}'.encode(), day), 'auto'), 's3'),
                        'aws4_request')
    signature = hmac.new(signing_key, to_sign.encode(), hashlib.sha256).hexdigest()
    return f'{base.scheme}://{base.netloc}{path}?{query_string}&X-Amz-Signature={signature}'


def play_url(key, now=None):
    now = now or datetime.now(timezone.utc)
    slot = now.replace(hour=now.hour - now.hour % PLAY_SLOT_HOURS, minute=0, second=0, microsecond=0)
    return sign_url('GET', key, PLAY_LINK_SECONDS, at=slot)


# ── Calls to R2 ─────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def _client():
    import boto3
    from botocore.config import Config
    return boto3.client(
        's3', endpoint_url=settings.R2_ENDPOINT_URL, region_name='auto',
        aws_access_key_id=settings.R2_ACCESS_KEY_ID, aws_secret_access_key=settings.R2_SECRET_ACCESS_KEY,
        config=Config(signature_version='s3v4', connect_timeout=5, read_timeout=20,
                      retries={'max_attempts': 3, 'mode': 'standard'},
                      request_checksum_calculation='when_required', response_checksum_validation='when_required'),
    )


def _call(action, **kwargs):
    from botocore.exceptions import BotoCoreError, ClientError
    try:
        return getattr(_client(), action)(Bucket=settings.R2_VIDEO_BUCKET, **kwargs)
    except (BotoCoreError, ClientError) as exc:
        logger.warning('R2 video %s failed: %s', action, exc)
        raise R2VideoError(str(exc)) from exc


def start_upload(key, size_bytes):
    """Open a multipart upload. Returns (upload id, part size, one signed PUT link per part)."""
    upload_id = _call(
        'create_multipart_upload', Key=key, ContentType='video/mp4',
        # The file behind a key never changes.
        CacheControl='private, max-age=604800, immutable',
    )['UploadId']
    part_size = part_size_for(size_bytes)
    now = datetime.now(timezone.utc)
    links = [
        sign_url('PUT', key, UPLOAD_LINK_SECONDS, {'partNumber': n, 'uploadId': upload_id}, at=now)
        for n in range(1, math.ceil(size_bytes / part_size) + 1)
    ]
    return upload_id, part_size, links


def finish_upload(key, upload_id, etags):
    """Join the parts. Returns the real size of the stored file."""
    try:
        _call('complete_multipart_upload', Key=key, UploadId=upload_id, MultipartUpload={
            'Parts': [{'PartNumber': n, 'ETag': etag} for n, etag in enumerate(etags, start=1)]})
    except R2VideoError as exc:
        if 'NoSuchUpload' not in str(exc):  # else: already joined by an earlier try; check the file below
            raise
    return _call('head_object', Key=key)['ContentLength']


def delete_files(video):
    """Remove the stored file (and any unfinished upload) of a Video row. Raises R2VideoError.

    Deleting something that is already gone succeeds, so this can be repeated safely.
    """
    if video.r2_upload_id:
        try:
            _call('abort_multipart_upload', Key=video.r2_key, UploadId=video.r2_upload_id)
        except R2VideoError as exc:
            if 'NoSuchUpload' not in str(exc):
                raise
    _call('delete_object', Key=video.r2_key)


def destroy(video):
    """Delete the stored file, then the row. If R2 fails the row stays, so the cleanup can retry."""
    delete_files(video)
    video._r2_files_deleted = True  # tells the post_delete signal there is nothing left to remove
    video.delete()
