import os
import shutil
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Optional

import fitz  # pymupdf
from PIL import Image

from config import MAX_OUTPUT_BYTES


# Quality floor: 96dpi/q50. Below that a handwritten note or a stamped
# signature stops being readable, and an illegible referral that fits is worse
# than an oversized one the user can still fix by dropping an attachment —
# which is what the frontend asks them to do when nothing here fits.
IMAGE_RECOMPRESSION_PASSES = [
    ("image_jpeg_150dpi_q75", 150, 75, False),
    ("image_jpeg_120dpi_q65", 120, 65, False),
    ("image_jpeg_96dpi_q55", 96, 55, False),
]

PAGE_RASTER_PASSES = [
    ("page_raster_96dpi_q50", 96, 50, False),
]


def compress_to_target(input_path: Path, max_bytes: int = MAX_OUTPUT_BYTES) -> dict:
    current = input_path
    passes_applied: List[str] = []

    # Pass 1: Lossless garbage collection + deflate compression
    p1_out = input_path.with_name("compressed_p1.pdf")
    _pass1_lossless(current, p1_out)
    if os.path.getsize(p1_out) < os.path.getsize(current):
        current = p1_out
        passes_applied.append("lossless_deflate")
    else:
        p1_out.unlink(missing_ok=True)

    if os.path.getsize(current) <= max_bytes:
        return _result(current, input_path, passes_applied, True)

    current = _finest_fitting_pass(
        current,
        input_path,
        IMAGE_RECOMPRESSION_PASSES,
        _pass_recompress_images,
        max_bytes,
        passes_applied,
    )

    if os.path.getsize(current) <= max_bytes:
        return _result(current, input_path, passes_applied, True)

    # Last resort: flatten pages to JPEG images. This loses selectable text, but
    # is much more effective for scan-heavy PDFs that still exceed the limit.
    current = _finest_fitting_pass(
        current,
        input_path,
        PAGE_RASTER_PASSES,
        _pass_rasterize_pages,
        max_bytes,
        passes_applied,
    )

    reached_target = os.path.getsize(current) <= max_bytes
    return _result(current, input_path, passes_applied, reached_target)


def _finest_fitting_pass(
    base: Path,
    input_path: Path,
    passes: list,
    render,
    max_bytes: int,
    passes_applied: List[str],
) -> Path:
    """Binary-search the rung list for the finest rung whose output still fits.

    Every rung re-encodes from `base`, never from the previous rung's output:
    chaining them stacked generational JPEG loss for no extra saving. Walking
    the rungs top-down also overshot — it stopped at the first rung under the
    limit, which is the first rung *rendered*, not the best one.
    """
    # ponytail: rungs are ordered finest-first so size is *roughly* monotonic;
    # bisection can miss a fitting rung if it isn't. Rendering all of them is
    # the upgrade path if that ever shows up.
    lo, hi = 0, len(passes) - 1
    fits = None
    smallest = None

    while lo <= hi:
        mid = (lo + hi) // 2
        label, target_dpi, quality, grayscale = passes[mid]
        candidate = input_path.with_name(f"compressed_{label}.pdf")

        try:
            render(base, candidate, target_dpi, quality, grayscale)
        except Exception:
            candidate.unlink(missing_ok=True)
            lo = mid + 1
            continue

        size = os.path.getsize(candidate)
        if smallest is None or size < os.path.getsize(smallest[1]):
            smallest = (label, candidate)

        if size <= max_bytes:
            fits = (label, candidate)
            hi = mid - 1
        else:
            lo = mid + 1

    chosen = fits or smallest
    if chosen is None:
        return base

    return _accept_smaller_candidate(base, chosen[1], chosen[0], passes_applied)


def _result(current: Path, input_path: Path, passes: List[str], reached: bool) -> dict:
    # Move final file to output path
    final_path = input_path.with_name("merged_final.pdf")
    shutil.move(str(current), str(final_path))
    # Clean up intermediate files
    intermediate_names = ["compressed_p1.pdf"]
    intermediate_names.extend(
        f"compressed_{label}.pdf" for label, *_ in IMAGE_RECOMPRESSION_PASSES
    )
    intermediate_names.extend(
        f"compressed_{label}.pdf" for label, *_ in PAGE_RASTER_PASSES
    )
    for name in intermediate_names:
        p = input_path.with_name(name)
        p.unlink(missing_ok=True)
    return {
        "path": final_path,
        "size_bytes": os.path.getsize(final_path),
        "passes_applied": passes,
        "compressed_to_target": reached,
    }


def _pass1_lossless(src: Path, dst: Path):
    with fitz.open(str(src)) as doc:
        try:
            # Lossless, and the only thing that helps a text-heavy LibreOffice
            # conversion — those embed whole font files and shrink at no rung.
            doc.subset_fonts()
        except Exception:
            pass

        doc.save(
            str(dst),
            garbage=4,
            deflate=True,
            deflate_images=True,
            deflate_fonts=True,
            use_objstms=1,
        )


def _pass_recompress_images(
    src: Path,
    dst: Path,
    target_dpi: int,
    quality: int,
    grayscale: bool,
):
    with fitz.open(str(src)) as doc:
        image_targets = _collect_image_targets(doc, target_dpi)

        for xref, target in image_targets.items():
            try:
                if _already_small_enough(doc, xref, target, grayscale):
                    continue

                pix = fitz.Pixmap(doc, xref)
                stream = _compressed_jpeg_stream(
                    pix,
                    target["long_px"],
                    target["short_px"],
                    quality,
                    grayscale,
                )
                original_size = _xref_stream_size(doc, xref)
                if stream and (original_size is None or len(stream) < original_size):
                    target["page"].replace_image(xref, stream=stream)
            except Exception:
                continue

        doc.save(str(dst), garbage=4, deflate=True, deflate_fonts=True, use_objstms=1)


def _pass_rasterize_pages(
    src: Path,
    dst: Path,
    target_dpi: int,
    quality: int,
    grayscale: bool,
):
    src_doc = fitz.open(str(src))
    out_doc = fitz.open()

    try:
        matrix = fitz.Matrix(target_dpi / 72, target_dpi / 72)

        for page in src_doc:
            # A page with real text is already cheap and rasterizing it only
            # destroys the text layer. Copy those through untouched.
            if page.get_text("text").strip():
                out_doc.insert_pdf(src_doc, from_page=page.number, to_page=page.number)
                continue

            pix = page.get_pixmap(matrix=matrix, alpha=False, colorspace=fitz.csRGB)
            image = pix.pil_image()
            stream = _image_to_jpeg_stream(image, quality, grayscale)

            rect = page.rect
            out_page = out_doc.new_page(width=rect.width, height=rect.height)
            out_page.insert_image(out_page.rect, stream=stream)

        out_doc.save(str(dst), garbage=4, deflate=True, use_objstms=1)
    finally:
        out_doc.close()
        src_doc.close()


def _accept_smaller_candidate(
    current: Path,
    candidate: Path,
    label: str,
    passes_applied: List[str],
) -> Path:
    if candidate.exists() and os.path.getsize(candidate) < os.path.getsize(current):
        passes_applied.append(label)
        return candidate

    candidate.unlink(missing_ok=True)
    return current


def _collect_image_targets(doc: fitz.Document, target_dpi: int) -> Dict[int, dict]:
    targets: Dict[int, dict] = {}

    for page in doc:
        for img_info in page.get_images(full=True):
            xref = img_info[0]
            rects = _image_rects(page, xref)
            if not rects:
                rects = [page.rect]

            for rect in rects:
                width_px = max(1, int((abs(rect.width) / 72) * target_dpi))
                height_px = max(1, int((abs(rect.height) / 72) * target_dpi))
                long_px = max(width_px, height_px)
                short_px = min(width_px, height_px)

                target = targets.setdefault(
                    xref,
                    {"page": page, "long_px": 1, "short_px": 1},
                )
                target["long_px"] = max(target["long_px"], long_px)
                target["short_px"] = max(target["short_px"], short_px)

    return targets


def _already_small_enough(
    doc: fitz.Document,
    xref: int,
    target: dict,
    grayscale: bool,
) -> bool:
    """True for a JPEG that is already at or below the rung's resolution.

    Re-encoding one of those saves close to nothing and loses a generation of
    quality every rung. Grayscale rungs still have work to do, so they never
    skip.
    """
    if grayscale:
        return False

    try:
        info = doc.extract_image(xref)
    except Exception:
        return False

    if info.get("ext") != "jpeg":
        return False

    width, height = info.get("width", 0), info.get("height", 0)
    if not width or not height:
        return False

    return (
        max(width, height) <= target["long_px"]
        and min(width, height) <= target["short_px"]
    )


def _image_rects(page: fitz.Page, xref: int):
    try:
        return page.get_image_rects(xref)
    except Exception:
        return []


def _compressed_jpeg_stream(
    pix: fitz.Pixmap,
    long_px: int,
    short_px: int,
    quality: int,
    grayscale: bool,
) -> bytes:
    image = pix.pil_image()
    image = _normalize_image(image, grayscale)

    image_long = max(image.size)
    image_short = min(image.size)
    scale = min(1.0, long_px / image_long, short_px / image_short)

    if scale < 0.995:
        new_size = (
            max(1, int(image.width * scale)),
            max(1, int(image.height * scale)),
        )
        image = image.resize(new_size, Image.Resampling.LANCZOS)

    return _image_to_jpeg_stream(image, quality, grayscale)


def _image_to_jpeg_stream(image: Image.Image, quality: int, grayscale: bool) -> bytes:
    image = _normalize_image(image, grayscale)
    out = BytesIO()
    image.save(
        out,
        format="JPEG",
        quality=quality,
        optimize=True,
        progressive=True,
    )
    return out.getvalue()


def _normalize_image(image: Image.Image, grayscale: bool) -> Image.Image:
    if grayscale:
        return image.convert("L")

    if image.mode in ("RGBA", "LA") or (
        image.mode == "P" and "transparency" in image.info
    ):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, "white")
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background

    if image.mode not in ("RGB", "L"):
        return image.convert("RGB")

    return image


def _xref_stream_size(doc: fitz.Document, xref: int) -> Optional[int]:
    try:
        stream = doc.xref_stream_raw(xref)
    except Exception:
        stream = None

    if stream:
        return len(stream)

    try:
        stream = doc.xref_stream(xref)
    except Exception:
        return None

    if stream:
        return len(stream)

    return None
