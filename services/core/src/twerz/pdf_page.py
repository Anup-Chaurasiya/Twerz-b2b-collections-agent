"""Single-use raster worker. No app imports, credentials or output files."""

import sys
from io import BytesIO
from typing import Any


def validate(data: bytes) -> int:
    from pypdf import PdfReader
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject

    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        raise ValueError
    reader = PdfReader(BytesIO(data), strict=True)
    if reader.is_encrypted or not 1 <= len(reader.pages) <= 6:
        raise ValueError
    forbidden = {
        "/AA",
        "/A",
        "/OpenAction",
        "/AcroForm",
        "/JavaScript",
        "/JS",
        "/EmbeddedFiles",
        "/EF",
        "/RichMedia",
        "/Launch",
        "/XFA",
        "/URI",
        "/Annots",
        "/Collection",
        "/Movie",
        "/Sound",
        "/GoToR",
        "/SubmitForm",
    }
    seen = set()
    stack: list[Any] = [reader.trailer]
    for _ in range(20000):
        if not stack:
            return len(reader.pages)
        obj = stack.pop()
        if isinstance(obj, IndirectObject):
            if obj.idnum in seen:
                continue
            seen.add(obj.idnum)
            stack.append(obj.get_object())
        elif isinstance(obj, DictionaryObject):
            if (
                forbidden.intersection(obj.keys())
                or obj.get("/Type") == "/EmbeddedFile"
            ):
                raise ValueError
            stack.extend(obj.values())
        elif isinstance(obj, ArrayObject):
            stack.extend(obj)
    raise ValueError


def main() -> None:
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (768 << 20, 768 << 20))
    import pypdfium2 as pdf  # type: ignore[import-untyped]

    data = sys.stdin.buffer.read(2097153)
    if len(data) > 2097152:
        raise ValueError
    count = validate(data)
    number = int(sys.argv[1])
    with pdf.PdfDocument(data) as doc:
        if len(doc) != count or not 1 <= number <= count:
            raise ValueError
        page = doc[number - 1]
        width, height = page.get_size()
        if not (1 <= width <= 4000 and 1 <= height <= 4000):
            raise ValueError
        bitmap = page.render(
            scale=min(2.5, 2000 / max(width, height)), grayscale=True, draw_annots=False
        )
        out = BytesIO()
        bitmap.to_pil().save(out, format="PNG")
        sys.stdout.buffer.write(bytes([count]) + out.getvalue())


if __name__ == "__main__":
    main()
