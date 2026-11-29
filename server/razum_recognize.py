"""Decode uploads inside a file and network sandbox for Razum's PD-17 reader."""
from contextlib import closing
from io import BytesIO
from pathlib import Path
import json
import os
import subprocess
import sys
import textwrap

import pypdfium2 as pdf
from PIL import Image, ImageOps

MAX_PAGES = 150
Image.MAX_IMAGE_PIXELS = 45_000_000


def workbook_lines(source):
    if source.suffix == ".xls":
        import xlrd
        workbook = xlrd.open_workbook(str(source), on_demand=True)
        try:
            for sheet in workbook.sheets():
                yield sheet.name
                for row in range(sheet.nrows):
                    yield "  |  ".join(str(value) for value in sheet.row_values(row) if value != "")
        finally:
            workbook.release_resources()
        return

    from openpyxl import load_workbook
    workbook = load_workbook(source, read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in workbook.worksheets:
            yield sheet.title
            for row in sheet.iter_rows(values_only=True):
                yield "  |  ".join(str(value) for value in row if value is not None)
    finally:
        workbook.close()


def office_pdf(source):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    if source.suffix in {".doc", ".docx"}:
        output = subprocess.run(["/usr/bin/textutil", "-convert", "txt", "-stdout", str(source)],
                                check=True, timeout=90, capture_output=True)
        lines = output.stdout.decode("utf-8", errors="replace").splitlines()
    else:
        lines = workbook_lines(source)
    pdfmetrics.registerFont(TTFont("ProjectText", "/System/Library/Fonts/Supplemental/Arial.ttf"))
    target = Path("office.pdf")
    document = canvas.Canvas(str(target), pagesize=(595, 842))
    page = 1
    height = 798
    document.setFont("ProjectText", 10)
    for line in lines:
        line = "".join(char if char.isprintable() else " " for char in line)
        for piece in textwrap.wrap(line, width=88) or [""]:
            if height < 44:
                document.showPage()
                page += 1
                if page > MAX_PAGES:
                    raise ValueError("Office document exceeds page limit")
                height = 798
                document.setFont("ProjectText", 10)
            document.drawString(36, height, piece)
            height -= 13
    document.save()
    return target


def normalize(source, config):
    extension = source.suffix.lower()
    if extension == ".pdf":
        return source
    if extension in {".doc", ".docx", ".xls", ".xlsx"}:
        return office_pdf(source)
    image_path = source
    if extension in {".heic", ".heif"}:
        image_path = Path("upload.jpg")
        subprocess.run([config["heif"], str(source), str(image_path)], check=True, timeout=40,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with Image.open(image_path) as input_image:
        image = ImageOps.exif_transpose(input_image)
        if image.width * image.height > Image.MAX_IMAGE_PIXELS:
            raise ValueError("Image exceeds pixel limit")
        image.thumbnail((3600, 3600))
        if "A" in image.getbands():
            background = Image.new("RGB", image.size, "white")
            background.paste(image, mask=image.getchannel("A"))
            image = background
        image.convert("RGB").save("photo.pdf", resolution=150)
    return Path("photo.pdf")


def recognize(source, config):
    sys.path.insert(0, config["tools"])
    from project_batch import READABLE, write_json
    from project_review import candidates

    original = normalize(source, config)
    samples = Path("readings")
    samples.mkdir()
    scans = {}
    # Copy pixels only into the review PDF. No actions, links, annotations,
    # attachments or scripts from the upload enter the live review collection.
    with pdf.PdfDocument(original) as document, pdf.PdfDocument.new() as safe:
        if not 0 < len(document) <= MAX_PAGES:
            raise ValueError("PDF page count outside intake limit")
        for index in range(len(document)):
            number = index + 1
            with closing(document[index]) as page, closing(page.get_textpage()) as text:
                width, height = page.get_size()
                if not 0 < width <= 20000 or not 0 < height <= 20000:
                    raise ValueError("Invalid page size")
                vector = text.get_text_bounded() or ""
                characters = len(READABLE.findall(vector))
                readable = characters >= 45 and vector.count("\ufffd") < max(2, characters // 10)
                if vector:
                    write_json(samples / f"{number}.json", {
                        "page": number, "size_pt": [width, height], "vector_text": vector,
                    })
                with closing(page.render(scale=min(3, 2250 / max(width, height)))) as bitmap:
                    raster = bitmap.to_pil().convert("RGB")
                if not readable:
                    Path(f"raster-{number}.bin").write_bytes(raster.convert("L").tobytes())
                    scans[str(number)] = [*raster.size, width, height]
                jpeg = BytesIO()
                raster.save(jpeg, format="JPEG", quality=89)
                image = pdf.PdfImage.new(safe)
                jpeg.seek(0)
                image.load_jpeg(jpeg, inline=True)
                image.set_matrix(pdf.PdfMatrix(width, 0, 0, height, 0, 0))
                with closing(safe.new_page(width, height)) as inserted:
                    inserted.insert_obj(image)
                    inserted.gen_content()
        rows = candidates(document, samples)
        safe.save("review.pdf")
    write_json(Path("rows.json"), rows)
    write_json(Path("scans.json"), scans)


if __name__ == "__main__":
    os.umask(0o077)
    config = json.loads(Path("parser.json").read_text())
    try:
        recognize(Path(sys.argv[1]).resolve(strict=True), config)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(type(error).__name__, file=sys.stderr)
        raise SystemExit(1)
