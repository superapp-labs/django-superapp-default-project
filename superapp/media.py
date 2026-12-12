"""Media on local disk (without S3) is private as on S3: SignedFileSystemStorage.url() is a link that works for
SIGNED_URL_MAX_AGE seconds, and serve() answers it once its signature and age check out, as S3 checks a presigned URL.
The signature is the access check: hand a link only to users who may see the file.

Uploads come from users and are served from the site's own origin, so none may become active content: every answer says
nosniff and carries a sandboxing Content-Security-Policy, and only raster images show in the browser. Anything else
(SVG, HTML and PDF included) downloads as application/octet-stream, which no page can load as a script or stylesheet."""

from pathlib import PurePosixPath
from urllib.parse import urlencode

from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.core.files.storage import FileSystemStorage, default_storage
from django.core.signing import BadSignature, TimestampSigner
from django.http import FileResponse, Http404
from django.utils.cache import patch_cache_control
from django.utils.csp import CSP
from django.views.decorators.csp import csp_override
from django.views.decorators.http import require_safe

# Shown in the browser; every other file downloads, PDFs too (a viewer under the sandboxing policy is untested).
INLINE_TYPES = {
    ".gif": "image/gif",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
# Whatever a file holds: no scripts, plugins, forms or same-origin access, and only the site may frame it.
POLICY = {"default-src": [CSP.NONE], "frame-ancestors": [CSP.SELF], "sandbox": True}


def signer():
    return TimestampSigner(salt="superapp.media")


class SignedFileSystemStorage(FileSystemStorage):
    """Files in MEDIA_ROOT behind signed links that expire (answered by serve)."""

    def url(self, name):
        signature = signer().sign(name).removeprefix(f"{name}:")  # "<timestamp>:<signature>"
        return f"{super().url(name)}?{urlencode({'signature': signature})}"


@require_safe
@csp_override(POLICY)
def serve(request, name):
    """The default storage's file for a genuine link from SignedFileSystemStorage.url() that hasn't expired; 404 for a
    wrong or old signature, a name outside the storage and a missing file alike."""
    try:
        signer().unsign(f"{name}:{request.GET.get('signature', '')}", max_age=settings.SIGNED_URL_MAX_AGE)
        file = default_storage.open(name)
    except (BadSignature, SuspiciousFileOperation, OSError):
        raise Http404
    path = PurePosixPath(name)
    content_type = INLINE_TYPES.get(path.suffix.lower())
    response = FileResponse(
        file,
        as_attachment=content_type is None,
        filename=path.name,
        content_type=content_type or "application/octet-stream",
    )
    response["X-Content-Type-Options"] = "nosniff"
    patch_cache_control(response, private=True, max_age=settings.SIGNED_URL_MAX_AGE)
    return response
