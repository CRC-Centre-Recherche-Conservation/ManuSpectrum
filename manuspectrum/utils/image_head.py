"""Whether the first bytes of a file are a picture Arches' Image Service Manager can serve."""

from manuspectrum.utils.search_thumbnail_fetchers import sniff_image_type

ACCEPTED_SIGNATURES = {"image/jpeg", "image/png", "image/tiff"}
BIGTIFF = (b"II+\x00", b"MM\x00+")


def readable_head(head):
    """Whether *head* starts like a JPEG, PNG or TIFF (BigTIFF included); an empty *head* is not."""
    return sniff_image_type(head) in ACCEPTED_SIGNATURES or head.startswith(BIGTIFF)
