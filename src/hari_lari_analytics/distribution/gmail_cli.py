"""`hari-lari-email`: set up and test the email delivery (plan t23).

    hari-lari-email whoami                         does the stored token allow sending email?
    hari-lari-email send --to <address> ...        send one email (the text, an image, documents)
    hari-lari-email send --dry-run --to <address>  render it, send nothing, optionally --eml <file>

The token is the one of `hari-lari-drive` (one consent covers Drive and Gmail send); the OAuth
client id and secret and the refresh token come from Secret Manager. Nothing secret is printed.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from hari_lari_analytics.distribution import settings
from hari_lari_analytics.distribution.gmail import (
    GmailChannel,
    GmailError,
    addresses,
    describe,
    gmail_session,
    render,
)
from hari_lari_analytics.distribution.message import Message, SendError
from hari_lari_analytics.distribution.oauth import GMAIL_SEND_SCOPE

TOKENINFO = "https://oauth2.googleapis.com/tokeninfo"
CONSENT_HINT = (
    "run `hari-lari-drive auth-url`, open the link, allow every box, then "
    '`hari-lari-drive exchange "<address>"` (docs/runbook.md, "Email")'
)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hari-lari-email", description=__doc__)
    p.add_argument("--gcp-project", default=None)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("whoami", help="check that the stored token may send email")
    send = sub.add_parser("send", help="send one email, or render it with --dry-run")
    send.add_argument("--to", required=True, help="one address, or several separated by commas")
    send.add_argument("--text", default=None, help="the text; the first line is the subject")
    send.add_argument("--text-file", type=Path, default=None, help="read the text from a file")
    send.add_argument("--image", type=Path, default=None, help="shown in the email body")
    send.add_argument("--doc", type=Path, action="append", default=[], help="an attachment")
    send.add_argument("--dry-run", action="store_true", help="render only: no credential, no send")
    send.add_argument("--eml", type=Path, default=None, help="with --dry-run, write the email here")
    return p


def message_from(args: argparse.Namespace) -> Message:
    text = args.text if args.text is not None else ""
    if args.text_file:
        text = args.text_file.read_text()
    for path in [args.image, *args.doc]:
        if path is not None and not path.is_file():
            raise GmailError(f"{path}: no such file")
    # like the router: a line with a link placeholder that has no link is left out
    return Message(text=text, image=args.image, documents=tuple(args.doc)).filled()


def token_scopes(session) -> list[str]:
    """Refresh the access token and ask Google which scopes it holds."""
    from google.auth.transport.requests import Request

    session.credentials.refresh(Request())
    url = f"{TOKENINFO}?{urllib.parse.urlencode({'access_token': session.credentials.token})}"
    try:
        with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310
            return str(json.load(response).get("scope", "")).split()
    except urllib.error.HTTPError as error:
        raise GmailError(f"Google could not describe the token ({error.code})") from None


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "send" and args.dry_run:
            message = message_from(args)
            for recipient in addresses(args.to):
                email = render(message, recipient)
                print(describe(email) + "\n")
                if args.eml:
                    args.eml.write_bytes(email.as_bytes())
                    print(f"Written to {args.eml}")
            print("Dry run: nothing was sent.")
            return 0
        session = gmail_session(
            settings.get_secret(settings.DRIVE_CLIENT_ID, args.gcp_project),
            settings.get_secret(settings.DRIVE_CLIENT_SECRET, args.gcp_project),
            settings.get_secret(settings.DRIVE_REFRESH_TOKEN, args.gcp_project),
        )
        if args.command == "whoami":
            try:
                scopes = token_scopes(session)
            except Exception as error:  # noqa: BLE001 - a refresh error names the scope problem
                raise GmailError(
                    f"Google refused the token for the Gmail send scope ({error}): {CONSENT_HINT}"
                ) from None
            if GMAIL_SEND_SCOPE not in scopes:
                raise GmailError(f"the token has no Gmail send scope: {CONSENT_HINT}")
            print("Email works: the stored token may send mail as its Google user.")
            return 0
        ids = GmailChannel(session).send(args.to, message_from(args))
        print(f"Sent {len(ids)} email(s): {', '.join(ids)}")
    except SendError as error:
        print(f"Error: {error} (sent before it: {', '.join(error.sent) or 'nothing'})",
              file=sys.stderr)  # fmt: skip
        return 1
    except (GmailError, settings.MissingSecret) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
