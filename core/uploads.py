"""Stops an oversized upload while it arrives. CSRF checks parse the whole body before any view can look at its size, so
without this a signed-in client could fill the server's temporary disk."""
from django.conf import settings
from django.core.files.uploadhandler import FileUploadHandler, SkipFile


class BoundedUploadHandler(FileUploadHandler):
    """First in FILE_UPLOAD_HANDLERS. The limit covers all files of a request; past it they are dropped, not stored,
    and the view still runs and can say so (request.p12_upload_too_large)."""

    total = 0

    def receive_data_chunk(self, raw_data, start):
        self.total += len(raw_data)
        if self.total > settings.P12_MAX_UPLOAD_BYTES:
            if self.request is not None:
                self.request.p12_upload_too_large = True
            raise SkipFile
        return raw_data

    def file_complete(self, file_size):
        return None
