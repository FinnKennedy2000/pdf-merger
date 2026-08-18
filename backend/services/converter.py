import asyncio
import email
import email.policy
import html
from html.parser import HTMLParser
import shutil
import uuid
from pathlib import Path

import img2pdf
from PIL import Image, ImageOps

from config import IMAGE_EXTS
from services.compressor import _normalize_image


async def convert_to_pdf(source: Path, dest_dir: Path) -> Path:
    ext = source.suffix.lower()
    out_path = dest_dir / (source.stem + ".pdf")

    if ext in IMAGE_EXTS:
        return _image_to_pdf(source, out_path)
    elif ext in (".doc", ".docx", ".rtf"):
        return await _docx_to_pdf(source, dest_dir)
    elif ext == ".eml":
        return await _eml_to_pdf(source, dest_dir)
    elif ext == ".pdf":
        shutil.copy2(source, out_path)
        return out_path
    else:
        raise ValueError(f"Unsupported file type: {ext}")


def _image_to_pdf(source: Path, out_path: Path) -> Path:
    ext = source.suffix.lower()

    if _is_passthrough_jpeg(source):
        # img2pdf embeds the JPEG stream verbatim. Re-encoding it at q90 first
        # only threw away a generation of quality before the compressor ran.
        normalized_path = source
    else:
        with Image.open(source) as img:
            # Fix EXIF rotation
            img = ImageOps.exif_transpose(img)

            if ext in (".gif", ".tif", ".tiff"):
                # Use first frame only
                img.seek(0)

            # Alpha used to become a full-resolution lossless PNG — by far the
            # biggest byte source in a merged doc. Flatten onto white and let it
            # be a JPEG like everything else.
            img = _normalize_image(img, grayscale=False)
            normalized_path = out_path.with_suffix(".jpg")
            img.save(normalized_path, "JPEG", quality=90, optimize=True)

    with open(out_path, "wb") as f:
        f.write(img2pdf.convert(str(normalized_path)))

    # Clean up temp normalized file if different from source
    if normalized_path != source:
        normalized_path.unlink(missing_ok=True)

    return out_path


def _is_passthrough_jpeg(source: Path) -> bool:
    """A baseline JPEG needing no rotation can go straight into img2pdf."""
    if source.suffix.lower() not in (".jpg", ".jpeg"):
        return False

    try:
        with Image.open(source) as img:
            if img.format != "JPEG" or img.mode not in ("RGB", "L"):
                return False
            exif = img.getexif()
        # 0x0112 = Orientation. Anything but "normal" needs a real re-encode.
        return exif.get(0x0112, 1) == 1
    except Exception:
        return False


async def _docx_to_pdf(source: Path, dest_dir: Path) -> Path:
    # Use a unique LibreOffice user installation to allow concurrent conversions
    lo_profile = f"/tmp/lo-{uuid.uuid4().hex}"

    proc = await asyncio.create_subprocess_exec(
        "soffice",
        "--headless",
        f"-env:UserInstallation=file://{lo_profile}",
        "--convert-to", "pdf",
        "--outdir", str(dest_dir),
        str(source),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
    except asyncio.TimeoutError:
        proc.kill()
        raise RuntimeError(f"LibreOffice conversion timed out for {source.name}")
    finally:
        # The profile is single-use; without this it accumulates in /tmp for the
        # container's lifetime (the session sweeper only walks TEMP_DIR).
        shutil.rmtree(lo_profile, ignore_errors=True)

    if proc.returncode != 0:
        raise RuntimeError(
            f"LibreOffice failed for {source.name}: stdout={stdout.decode()!r} stderr={stderr.decode()!r}"
        )

    out_path = dest_dir / (source.stem + ".pdf")
    if not out_path.exists():
        raise RuntimeError(f"LibreOffice did not produce output for {source.name}")

    return out_path


async def _eml_to_pdf(source: Path, dest_dir: Path) -> Path:
    """Render an email's headers + body as HTML, then let LibreOffice make the PDF.

    Attachments are handled upstream in the upload route, which fans them out
    into their own files the way a .zip does.
    """
    msg = email.message_from_bytes(source.read_bytes(), policy=email.policy.default)

    html_path = dest_dir / (source.stem + ".html")
    html_path.write_text(_eml_html(msg), encoding="utf-8", errors="replace")
    try:
        return await _docx_to_pdf(html_path, dest_dir)
    finally:
        html_path.unlink(missing_ok=True)


def _eml_html(msg: email.message.EmailMessage) -> str:
    header_rows = "".join(
        f"<tr><td><b>{name}</b></td><td>{html.escape(str(msg[name]))}</td></tr>"
        for name in ("From", "To", "Cc", "Date", "Subject")
        if msg[name]
    )

    body = msg.get_body(preferencelist=("html", "plain"))
    if body is None:
        body_html = ""
    elif body.get_content_subtype() == "html":
        body_html = _scrub_html(body.get_content())
    else:
        body_html = f"<pre>{html.escape(body.get_content())}</pre>"

    return f'<meta charset="utf-8"><table>{header_rows}</table><hr>{body_html}'


# Email bodies are untrusted. LibreOffice will happily fetch whatever the HTML
# points at while rendering — remote URLs (SSRF, read receipts) and file:// paths
# (local disclosure into the output PDF) alike. Keep the text and basic
# formatting, drop every tag that can reference a resource and every attribute.
_KEEP_TAGS = {
    "p", "br", "div", "span", "b", "strong", "i", "em", "u", "s", "sub", "sup",
    "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "dl", "dt", "dd",
    "blockquote", "pre", "code", "hr", "table", "thead", "tbody", "tr", "td", "th",
}
_DROP_CONTENT_TAGS = {"script", "style", "head", "title"}


class _HtmlScrubber(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._muted = 0

    def handle_starttag(self, tag, attrs):
        if tag in _DROP_CONTENT_TAGS:
            self._muted += 1
        elif not self._muted and tag in _KEEP_TAGS:
            self.parts.append(f"<{tag}>")

    def handle_endtag(self, tag):
        if tag in _DROP_CONTENT_TAGS:
            self._muted = max(0, self._muted - 1)
        elif not self._muted and tag in _KEEP_TAGS:
            self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        if not self._muted:
            self.parts.append(html.escape(data))


def _scrub_html(raw: str) -> str:
    scrubber = _HtmlScrubber()
    scrubber.feed(raw)
    scrubber.close()
    return "".join(scrubber.parts)


def eml_attachments(source: Path):
    """Yield (filename, bytes) for each real attachment in an .eml."""
    msg = email.message_from_bytes(source.read_bytes(), policy=email.policy.default)
    for part in msg.iter_attachments():
        name = part.get_filename()
        payload = part.get_payload(decode=True)
        if name and payload:
            yield name, payload
