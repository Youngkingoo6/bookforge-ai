"""Coordinate checks shared by scan extraction and EPUB layout."""

from .layout_settings import LAYOUT

SOURCE_CROP_PADDING = 1.5


def same_row_gap(left, right, page_width):
    """Return the horizontal gap as a fraction of page width for aligned boxes."""
    vertical_overlap = min(left[3], right[3]) - max(left[1], right[1])
    if vertical_overlap <= 0 or right[0] < left[2]:
        return None
    return (right[0] - left[2]) / page_width


def article_icon_matches(icon, label, width, height, layout=LAYOUT):
    gap = same_row_gap(icon, label, width)
    w, h = icon[2] - icon[0], icon[3] - icon[1]
    label_h = label[3] - label[1]
    return (.7 * h <= w <= 1.4 * h and h >= max(1.5 * label_h, .033 * height)
            and icon[1] <= (label[1] + label[3]) / 2 <= icon[3]
            and gap is not None and gap <= layout.section_icon_gap
            and icon[2] - icon[0] <= layout.section_icon_width * width
            and icon[3] - icon[1] <= layout.section_icon_height * height)
