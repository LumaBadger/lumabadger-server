"""Shared video scaling and dimension helpers for transcoding paths."""

EVEN_CROP_FILTER = "crop=trunc(iw/2)*2:trunc(ih/2)*2"


def scale_filter(max_height: int) -> str:
    """Return a width-preserving filter capped at ``max_height``."""
    return f"scale=-2:min(ih\\,{max_height})"


def output_dimensions(
    width: int | None,
    height: int | None,
    max_height: int | None,
) -> tuple[int | None, int | None]:
    """Return the even dimensions FFmpeg writes after scaling and cropping."""
    if width is None or height is None or width <= 0 or height <= 0:
        return (None, None)
    target_width = width
    target_height = height
    if max_height is not None and height > max_height:
        target_height = max_height
        scaled_width = width * target_height / height
        target_width = max(2, int(round(scaled_width / 2)) * 2)
    return (
        max(2, target_width - target_width % 2),
        max(2, target_height - target_height % 2),
    )
