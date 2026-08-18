"""Self-check for .eml support: body renders, attachments are extracted.

The PDF leg needs LibreOffice (present in the Docker image, often not locally),
so it is skipped when soffice is missing.
"""
import asyncio
import email
import email.policy
import shutil
import sys
import tempfile
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.converter import _eml_html, convert_to_pdf, eml_attachments


def _sample_eml(path: Path) -> Path:
    msg = EmailMessage()
    msg["From"] = "sender@example.com"
    msg["Subject"] = "Referral <urgent> & follow-up"
    msg.set_content("Plain text fallback")
    msg.add_alternative(
        '<p>Hello <b>world</b> from the body</p>'
        '<img src="http://evil.example/beacon.png">'
        '<img src="file:///etc/passwd">'
        '<style>body{background:url(http://evil.example/x)}</style>'
        '<script>fetch("http://evil.example")</script>'
        '<a href="http://evil.example">link text</a>',
        subtype="html",
    )
    msg.add_attachment(b"%PDF-1.4 fake", maintype="application", subtype="pdf", filename="../scan.pdf")
    msg.add_attachment(b"nope", maintype="application", subtype="octet-stream", filename="virus.exe")
    path.write_bytes(msg.as_bytes())
    return path


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        eml = _sample_eml(tmp / "mail.eml")
        msg = email.message_from_bytes(eml.read_bytes(), policy=email.policy.default)

        body_html = _eml_html(msg)
        assert "Hello <b>world</b>" in body_html, body_html
        assert "Referral &lt;urgent&gt; &amp; follow-up" in body_html, body_html
        assert "sender@example.com" in body_html, body_html
        assert "Plain text fallback" not in body_html, "html part should win over plain"
        assert "link text" in body_html, "anchor text should survive"
        for leaked in ("evil.example", "file:///etc/passwd", "<img", "<script", "<style", "href", "src"):
            assert leaked not in body_html, f"{leaked!r} survived scrubbing: {body_html}"

        atts = list(eml_attachments(eml))
        assert [n for n, _ in atts] == ["../scan.pdf", "virus.exe"], atts
        assert atts[0][1] == b"%PDF-1.4 fake", "attachment payload not decoded"

        if shutil.which("soffice"):
            out = asyncio.run(convert_to_pdf(eml, tmp))
            assert out.exists() and out.suffix == ".pdf", out
            import fitz
            with fitz.open(out) as doc:
                text = "".join(page.get_text() for page in doc)
            assert "Hello world" in text.replace("\n", " "), text
            assert "sender@example.com" in text, text
        else:
            print("skipped soffice leg (not installed)")

    print("OK")


if __name__ == "__main__":
    main()
