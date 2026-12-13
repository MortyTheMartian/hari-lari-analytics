"""Email: the message rendered as a MIME email, and the channel that sends it through the Gmail
API as the Google user of the Drive consent (plan t23).

An email endpoint's address is one or more email addresses, separated by commas. Each address
gets its own email (nobody sees the others, and one bad address does not hide the rest).

What a message becomes:

- **Subject:** the first line of the text (the headline of a caption), cut at 120 characters;
  without text the name of the first file.
- **Body:** the text as plain text, and as HTML with the image shown on top, paragraphs from the
  blank lines and links you can click. A text with an image or a document may have the 1,024
  characters of a Telegram caption; email has no limit of its own, and Telegram stays the
  strictest channel.
- **Attachments:** the documents (the PDF, the Excel lines). The image is part of the HTML.
- **From:** left out. Gmail sends from the account of the token.

The session is anything with a `requests`-style `.request(method, url, ...)`, so the tests need
no network. `hari_lari_analytics.distribution.oauth.google_session` builds the real one.
"""

from __future__ import annotations

import html
import mimetypes
import re
import time
from collections.abc import Callable
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path

from hari_lari_analytics.distribution.message import Message, SendError
from hari_lari_analytics.distribution.notices import scrub
from hari_lari_analytics.distribution.oauth import GMAIL_SEND_SCOPE, Session, google_session

SEND_URL = "https://gmail.googleapis.com/upload/gmail/v1/users/me/messages/send"
SCOPES = [GMAIL_SEND_SCOPE]  # what the send asks of the token
TIMEOUT_SECONDS = 120
MAX_RETRIES = 3
# Gmail refuses a message over 25 MB, counted after the base64 encoding of the attachments
MAX_MESSAGE_BYTES = 25 * 1024 * 1024
MAX_SUBJECT = 120

ADDRESS = re.compile(r"^[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+$")
URL = re.compile(r"https?://[^\s<>\"']+")


class GmailError(RuntimeError):
    """A failed Gmail call or an email that cannot be sent. The text never holds a token."""


def gmail_session(client_id: str, client_secret: str, refresh_token: str) -> Session:
    """A session that acts as the Google user who gave consent (see `hari-lari-drive`)."""
    return google_session(client_id, client_secret, refresh_token, SCOPES)


# ---- rendering ---------------------------------------------------------------------------


def addresses(value: str) -> list[str]:
    """The recipients of an endpoint's address: separated by commas, semicolons or spaces."""
    found = [a for a in re.split(r"[,;\s]+", value.strip()) if a]
    bad = [a for a in found if not ADDRESS.match(a)]
    if bad:
        raise GmailError(f"not an email address: {', '.join(bad)}")
    if not found:
        raise GmailError("the email endpoint has no address")
    return found


def subject_of(message: Message) -> str:
    """The first non-empty line of the text, else the name of the first file."""
    for line in message.text.splitlines():
        if line.strip():
            text = line.strip()
            break
    else:
        files = message.file_names
        text = Path(files[0]).stem if files else "Hari Lari"
    return text if len(text) <= MAX_SUBJECT else text[: MAX_SUBJECT - 1].rstrip() + "…"


def html_of(text: str, image_cid: str | None = None) -> str:
    """The text as a small HTML page: the image on top, a paragraph per block of lines, a
    line break per line, and every web address a link. Everything is escaped first."""
    blocks = [b for b in re.split(r"\n\s*\n", text.strip()) if b.strip()] if text.strip() else []
    body = []
    if image_cid:
        body.append(f'<p><img src="cid:{image_cid}" alt="" style="max-width:100%;height:auto"></p>')
    for block in blocks:
        lines = [_linked(line) for line in block.strip("\n").split("\n")]
        body.append(f"<p>{'<br>'.join(lines)}</p>")
    return (
        '<html><body style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;'
        f'font-size:15px;line-height:1.45;color:#222">{"".join(body)}</body></html>'
    )


def _linked(line: str) -> str:
    out, last = [], 0
    for match in URL.finditer(line):
        url = match.group(0).rstrip(".,;:!?)")
        end = match.start() + len(url)
        out.append(html.escape(line[last : match.start()]))
        out.append(f'<a href="{html.escape(url, quote=True)}">{html.escape(url)}</a>')
        last = end
    out.append(html.escape(line[last:]))
    return "".join(out)


def render(message: Message, recipient: str) -> EmailMessage:
    """The email for one recipient. The text of the message must already be filled."""
    email = EmailMessage()
    email["To"] = recipient
    email["Subject"] = subject_of(message)
    email.set_content(message.text.strip() or "(see the attachments)")
    cid = make_msgid(domain="hari-lari")[1:-1] if message.image else None
    email.add_alternative(html_of(message.text, cid), subtype="html")
    if message.image is not None:
        maintype, subtype = _mime(message.image)
        email.get_payload()[1].add_related(
            message.image.read_bytes(),
            maintype,
            subtype,
            cid=f"<{cid}>",
            filename=message.image.name,
        )
    for document in message.documents:
        maintype, subtype = _mime(document)
        email.add_attachment(
            document.read_bytes(), maintype=maintype, subtype=subtype, filename=document.name
        )
    return email


def _mime(path: Path) -> tuple[str, str]:
    kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    maintype, _, subtype = kind.partition("/")
    return maintype, subtype


# ---- the channel -------------------------------------------------------------------------


class GmailChannel:
    """The email channel: one email per address of the endpoint, sent through the Gmail API.
    A 429 or a 5xx is tried again after a pause; anything else (a refused token, a bad address)
    fails at once. The ids it returns are Gmail's message ids."""

    def __init__(
        self,
        session: Session,
        *,
        sleep: Callable[[float], None] = time.sleep,
        max_retries: int = MAX_RETRIES,
    ) -> None:
        self.session = session
        self._sleep = sleep
        self._max_retries = max_retries

    def send(self, address: str, message: Message) -> list[str]:
        sent: list[str] = []
        try:
            recipients = addresses(address)
            for recipient in recipients:
                sent.append(self._send_one(render(message, recipient)))
        except Exception as error:
            raise SendError(error, sent) from error
        return sent

    def _send_one(self, email: EmailMessage) -> str:
        raw = email.as_bytes()
        if len(raw) > MAX_MESSAGE_BYTES:
            raise GmailError(
                f"the email is {len(raw) / 1e6:.1f} MB, over Gmail's "
                f"{MAX_MESSAGE_BYTES // 1024 // 1024} MB limit"
            )
        for attempt in range(self._max_retries + 1):
            last = attempt == self._max_retries
            try:
                response = self.session.request(
                    "POST",
                    SEND_URL,
                    params={"uploadType": "media"},
                    headers={"Content-Type": "message/rfc822"},
                    data=raw,
                    timeout=TIMEOUT_SECONDS,
                )
            except OSError as error:
                if last:
                    raise GmailError(f"Gmail send: {scrub(str(error))}") from None
                self._sleep(2**attempt)
                continue
            if response.status_code < 300:
                return str(response.json().get("id", ""))
            if response.status_code in (429, 500, 502, 503, 504) and not last:
                self._sleep(2**attempt)
                continue
            raise GmailError(f"Gmail send failed ({response.status_code}): {_reason(response)}")
        raise AssertionError("unreachable")  # pragma: no cover


def _reason(response) -> str:
    try:
        error = response.json().get("error", {})
        return scrub(str(error.get("message") or error))[:300]
    except ValueError:
        return scrub(str(getattr(response, "text", "")))[:300]


def describe(email: EmailMessage) -> str:
    """What a dry run shows: the headers, the parts and the plain text of the email."""
    parts = [
        f"{part.get_content_type()}" + (f" ({part.get_filename()})" if part.get_filename() else "")
        for part in email.walk()
        if not part.is_multipart()
    ]
    body = email.get_body(preferencelist=("plain",))
    text = body.get_content().strip() if body else ""
    return f"To: {email['To']}\nSubject: {email['Subject']}\nParts: {', '.join(parts)}\n\n{text}"
