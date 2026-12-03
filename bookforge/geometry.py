"""Coordinate checks shared by scan extraction and EPUB layout."""


SOURCE_CROP_PADDING = 1.5


def boxes_near(left, right, width, height, *, x_tolerance=.00002, y_tolerance=.00002):
    """Compare page-relative offsets on each axis."""
    tolerances = (x_tolerance * width, y_tolerance * height) * 2
    return all(abs(a - b) <= tolerance for a, b, tolerance in zip(left, right, tolerances, strict=True))


def same_row_gap(left, right, page_width):
    """Return the horizontal gap as a fraction of page width for aligned boxes."""
    vertical_overlap = min(left[3], right[3]) - max(left[1], right[1])
    if vertical_overlap <= 0 or right[0] < left[2]:
        return None
    return (right[0] - left[2]) / page_width


def article_label(text):
    label = "".join((text or "").casefold().split())
    return label in {"新闻摘录", "案例研究", "newsexcerpt", "newsexcerpts", "casestudy", "casestudies"}


def article_icon_matches(icon, label, width, height):
    gap = same_row_gap(icon, label, width)
    return (gap is not None and gap <= .04 and icon[2] - icon[0] <= .12 * width
            and icon[3] - icon[1] <= .08 * height)
