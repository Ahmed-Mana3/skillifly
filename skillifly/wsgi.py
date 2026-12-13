"""
WSGI config for skillifly project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/howto/deployment/wsgi/
"""

import os
from urllib.parse import unquote_to_bytes

from django.core.handlers.wsgi import WSGIHandler
from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'skillifly.settings')


def decoded_path_info(path):
    """``/media/%D9%8A.png`` -> the form WSGI expects (bytes decoded, shown as latin-1).

    Gunicorn and other WSGI servers decode the percent-escapes of the request path before
    calling Django. Vercel's Python runtime hands the path over still encoded, so a URL with an
    Arabic file name, a space or any escaped character never matches a route or a stored file.
    """
    if '%' not in path:
        return path
    return unquote_to_bytes(path).decode('iso-8859-1')


class PathDecodingWSGIHandler(WSGIHandler):
    """Django's handler, decoding PATH_INFO first (used only on Vercel)."""

    def __call__(self, environ, start_response):
        environ['PATH_INFO'] = decoded_path_info(environ.get('PATH_INFO', ''))
        return super().__call__(environ, start_response)


application = get_wsgi_application()
if os.environ.get('VERCEL'):
    application = PathDecodingWSGIHandler()
