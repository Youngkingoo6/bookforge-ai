"""Read the device thumbnail key and cover using the installed calibre runtime."""

import base64
from io import BytesIO
import json
import sys


def main():
    from calibre.devices.kindle.driver import KINDLE2, thumbnail_filename
    from calibre.ebooks.mobi.reader.headers import MetadataHeader
    from calibre.utils.logging import default_log
    from PIL import Image

    with open(sys.argv[1], "rb") as stream:
        name = thumbnail_filename(stream)
        stream.seek(0)
        header = MetadataHeader(stream, default_log)
        offset = getattr(header.exth, "cover_offset", None)
        if not name or offset is None:
            print("null")
            return
        data = header.section_data(header.first_image_index + offset)
    with Image.open(BytesIO(data)) as image:
        image.thumbnail((KINDLE2.THUMBNAIL_HEIGHT, KINDLE2.THUMBNAIL_HEIGHT), Image.Resampling.LANCZOS)
        out = BytesIO()
        image.convert("RGB").save(out, "JPEG", quality=88)
    print(json.dumps({"name": name, "jpeg": base64.b64encode(out.getvalue()).decode("ascii")}))


if __name__ == "__main__":
    main()
