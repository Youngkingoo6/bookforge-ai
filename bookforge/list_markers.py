"""Recover printed list markers when OCR returns Markdown dashes."""

import re

import pymupdf as pdf


LIST_MARKER = re.compile(r"(?m)^[ \t\u3000]*(?P<marker>\\?-(?=[ \t\u3000]|$)|[•·])")


def _ink_components(rows):
    remaining = {(x, y) for y, row in enumerate(rows) for x in row}
    while remaining:
        x, y = remaining.pop()
        stack = [(x, y)]
        left = right = x
        top = bottom = y
        area = 1
        while stack:
            x, y = stack.pop()
            for point in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if point in remaining:
                    remaining.remove(point)
                    stack.append(point)
                    left, right = min(left, point[0]), max(right, point[0])
                    top, bottom = min(top, point[1]), max(bottom, point[1])
                    area += 1
        yield left, top, right, bottom, area


def _printed_markers(page, source, count):
    scale = 3
    right = min(source.x1, source.x0 + 47)
    bottom = min(source.y1, source.y0 + 13) if count == 1 else source.y1
    clip = pdf.Rect(source.x0 - 4, source.y0 - 1.5, right, bottom + 1.5) & page.rect
    if clip.is_empty:
        return []
    raster = page.get_pixmap(matrix=pdf.Matrix(scale, scale), clip=clip, colorspace=pdf.csGRAY, alpha=False)
    pixels = raster.samples_mv
    rows = [{x for x, value in enumerate(pixels[y * raster.stride:y * raster.stride + raster.width]) if value < 165}
            for y in range(raster.height)]
    candidates = []
    for left, top, right, bottom, area in _ink_components(rows):
        width, height = right - left + 1, bottom - top + 1
        if not (3 <= width <= 25 and 1 <= height <= 15 and 0 < left < right < raster.width - 1
                and 0 < top <= bottom < raster.height - 1 and (raster.x + left) / scale <= source.x0 + 34):
            continue
        band = set().union(*rows[top:bottom + 1])
        if any(x < left - 1 for x in band):
            continue
        following = min((x for x in band if x > right), default=raster.width)
        if following == raster.width or not 4 <= following - right <= 47:
            continue
        shape = width / height
        density = area / (width * height)
        center_y = (raster.y + (top + bottom) / 2) / scale
        if width <= 14 and height >= 3 and .63 <= shape <= 1.65 and density >= .57:
            candidates.append((center_y, left, True))
        elif shape >= 2.4 and density >= .5:
            candidates.append((center_y, left, False))
    first_row = [left for y, left, _ in candidates if y <= source.y0 + 11]
    if not first_row:
        return []
    column = min(first_row)
    # Wrapped text can start farther left than the list markers. Follow the first marker's column.
    return [round_dot for _, _, round_dot in sorted(item for item in candidates if abs(item[1] - column) <= 7)]


def format_list_markers(text, page, bounds):
    marks = list(LIST_MARKER.finditer(text))
    if not marks or not any(mark.group("marker").endswith("-") for mark in marks):
        return text
    # A dash after an unmarked line in plain OCR text has no reliable position in the source.
    if marks[0].start() != 0:
        return text
    markers = _printed_markers(page, pdf.Rect(bounds), len(marks))
    if len(markers) != len(marks):
        return text
    for mark, round_dot in reversed(list(zip(marks, markers, strict=True))):
        if round_dot and mark.group("marker").endswith("-"):
            start, end = mark.span("marker")
            text = text[:start] + "•" + text[end:]
    return text
