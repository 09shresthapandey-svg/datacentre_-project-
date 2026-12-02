class InvalidImage(Exception):
    """The uploaded bytes are not a readable image (a permanent, per-job failure)."""


class BlobNotFound(Exception):
    """The image object is missing from object storage."""


class PayloadTooLarge(Exception):
    """Upload is bigger than MAX_UPLOAD_MB."""


class PublishError(Exception):
    """The job could not be put on the queue."""
