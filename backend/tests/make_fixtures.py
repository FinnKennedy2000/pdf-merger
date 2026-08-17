"""Generate one dummy test document per supported upload type.

    python tests/make_fixtures.py [outdir]      # default: tests/fixtures/

Everything is generated, so the output directory is gitignored rather than
committed. Covers every extension in config.ALLOWED_EXTS.
"""

import sys
import zipfile
from pathlib import Path

import fitz
from PIL import Image, ImageDraw

PAGES = 3
PAGE_W, PAGE_H = 595, 842  # A4 points

LOREM = (
    "This is dummy content generated for testing the PDF Merger upload, "
    "conversion, merge and compression pipeline. It exists only to give the "
    "converter something with real text flow to lay out."
)


def _label(draw_text, page_no, total, kind):
    return f"{kind} - page {page_no} of {total}"


# ── PDF ───────────────────────────────────────────────────────────────────────
def _write_pdf(path: Path, sizes: list, kind: str) -> Path:
    doc = fitz.open()
    total = len(sizes)
    for n, (w, h) in enumerate(sizes, start=1):
        page = doc.new_page(width=w, height=h)
        page.insert_text((60, 80), _label(None, n, total, kind), fontsize=22)
        page.insert_textbox(fitz.Rect(60, 120, w - 60, h - 60), LOREM, fontsize=12)
    doc.save(path)
    doc.close()
    return path


PORTRAIT = (PAGE_W, PAGE_H)
LANDSCAPE = (PAGE_H, PAGE_W)


def make_pdfs(out: Path) -> list:
    mixed = [PORTRAIT if n % 2 else LANDSCAPE for n in range(1, PAGES + 1)]
    return [
        # Mixed-orientation is the one that catches merge/compress geometry bugs.
        _write_pdf(out / "sample.pdf", mixed, "SAMPLE PDF (mixed)"),
        _write_pdf(out / "sample_portrait.pdf", [PORTRAIT] * PAGES, "SAMPLE PDF (portrait)"),
        _write_pdf(out / "sample_landscape.pdf", [LANDSCAPE] * PAGES, "SAMPLE PDF (landscape)"),
        # A rotated page carries /Rotate rather than swapped dimensions — a
        # separate case from a natively landscape page.
        _write_rotated_pdf(out / "sample_rotated.pdf"),
    ]


def _write_rotated_pdf(path: Path) -> Path:
    doc = fitz.open()
    for rot in (0, 90, 180, 270):
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        page.insert_text((60, 80), f"SAMPLE PDF - /Rotate {rot}", fontsize=22)
        page.set_rotation(rot)
    doc.save(path)
    doc.close()
    return path


# ── Images ───────────────────────────────────────────────────────────────────
def _image(text: str, w: int, h: int, mode: str = "RGB") -> Image.Image:
    img = Image.new(mode, (w, h), "white" if mode != "RGBA" else (255, 255, 255, 0))
    d = ImageDraw.Draw(img)
    fill = "black" if mode != "RGBA" else (0, 0, 0, 255)
    d.rectangle([20, 20, w - 20, h - 20], outline=fill, width=6)
    d.text((60, 60), text, fill=fill)
    # A gradient block keeps the file from compressing to nothing, so the
    # compressor's image passes have something real to shrink.
    for y in range(200, h - 200):
        shade = int(255 * (y - 200) / (h - 400))
        d.line([(60, y), (w - 60, y)], fill=(shade, 120, 255 - shade))
    return img


ORIENTATIONS = {"portrait": (1200, 1600), "landscape": (1600, 1200)}


def make_images(out: Path) -> list:
    made = []

    for orient, (w, h) in ORIENTATIONS.items():
        for ext, kwargs in [
            (".jpg", {"quality": 92}),
            (".jpeg", {"quality": 92}),
            (".png", {}),
            (".webp", {"quality": 90}),
        ]:
            path = out / f"sample_{orient}{ext}"
            kind = ext.lstrip(".").upper()
            _image(f"SAMPLE {kind} ({orient})", w, h).save(path, **kwargs)
            made.append(path)

        # GIF: palette mode and multi-frame — converter must take frame 0 only.
        gif = out / f"sample_{orient}.gif"
        frames = [
            _image(f"SAMPLE GIF ({orient}) - frame {i}", w, h).convert("P", palette=Image.ADAPTIVE)
            for i in range(1, 4)
        ]
        frames[0].save(gif, save_all=True, append_images=frames[1:], duration=400, loop=0)
        made.append(gif)

        # TIFF: multi-page, same first-frame-only path. Both extensions.
        tiff_pages = [
            _image(f"SAMPLE TIFF ({orient}) - page {i} of {PAGES}", w, h)
            for i in range(1, PAGES + 1)
        ]
        for ext in (".tif", ".tiff"):
            path = out / f"sample_{orient}{ext}"
            tiff_pages[0].save(
                path, save_all=True, append_images=tiff_pages[1:], compression="tiff_deflate"
            )
            made.append(path)

        # Alpha PNG — exercises the RGBA flattening branch in the compressor.
        alpha = out / f"sample_{orient}_alpha.png"
        _image(f"SAMPLE PNG alpha ({orient})", w, h, mode="RGBA").save(alpha)
        made.append(alpha)

    return made


# ── RTF ──────────────────────────────────────────────────────────────────────
def make_rtf(out: Path, name: str = "sample.rtf", landscape: bool = False) -> Path:
    path = out / name
    orient = "landscape" if landscape else "portrait"
    # A4 in twips; \landscape flips the page for LibreOffice.
    setup = r"\paperw16838\paperh11906\landscape" if landscape else r"\paperw11906\paperh16838"

    body = []
    for n in range(1, PAGES + 1):
        body.append(r"\fs44\b " + f"SAMPLE RTF ({orient}) - page {n} of {PAGES}" + r"\b0\fs24\par")
        body.append(LOREM + r"\par")
        if n < PAGES:
            body.append(r"\page")

    path.write_text(
        r"{\rtf1\ansi\deff0{\fonttbl{\f0 Helvetica;}}" + setup + "\n".join(body) + "}"
    )
    return path


# ── DOCX ─────────────────────────────────────────────────────────────────────
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def make_docx(out: Path, landscape: bool = False) -> Path:
    orient = "landscape" if landscape else "portrait"
    path = out / f"sample_{orient}.docx"

    paras = []
    for n in range(1, PAGES + 1):
        paras.append(
            f'<w:p><w:r><w:rPr><w:b/><w:sz w:val="44"/></w:rPr>'
            f'<w:t>SAMPLE DOCX ({orient}) - page {n} of {PAGES}</w:t></w:r></w:p>'
            f'<w:p><w:r><w:t xml:space="preserve">{LOREM}</w:t></w:r></w:p>'
        )
        if n < PAGES:
            paras.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')

    # A4 in twentieths of a point.
    pg_sz = (
        '<w:pgSz w:w="16838" w:h="11906" w:orient="landscape"/>'
        if landscape
        else '<w:pgSz w:w="11906" w:h="16838"/>'
    )

    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}"><w:body>{"".join(paras)}'
        f'<w:sectPr>{pg_sz}</w:sectPr></w:body></w:document>'
    )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )

    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Target="word/document.xml" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"/>'
        '</Relationships>'
    )

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)

    return path


# ── ZIP ──────────────────────────────────────────────────────────────────────
def make_zip(out: Path, members: list) -> Path:
    path = out / "sample.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for m in members:
            z.write(m, arcname=m.name)
        # Nested zips are skipped by the uploader; include one to prove it.
        z.writestr("nested.zip", b"PK\x05\x06" + b"\x00" * 18)
        # A disallowed type, likewise skipped.
        z.writestr("notes.txt", "should be ignored by _process_zip")
    return path


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "fixtures"
    out.mkdir(parents=True, exist_ok=True)

    made = make_pdfs(out)
    made += make_images(out)
    made.append(make_rtf(out, "sample_portrait.rtf"))
    made.append(make_rtf(out, "sample_landscape.rtf", landscape=True))
    made.append(make_docx(out))
    made.append(make_docx(out, landscape=True))
    # LibreOffice sniffs content, not extension, so an RTF payload named .doc
    # exercises the .doc branch. It is NOT a real OLE2 binary .doc file.
    made.append(make_rtf(out, "sample_rtf_payload.doc"))

    zip_members = [
        out / "sample_portrait.pdf",
        out / "sample_landscape.jpg",
        out / "sample_portrait.png",
    ]
    made.append(make_zip(out, zip_members))

    for p in sorted(made):
        print(f"{p.stat().st_size:>9,}  {p.name}")
    print(f"\n{len(made)} files in {out}")


if __name__ == "__main__":
    main()
