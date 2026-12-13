"""One Google OAuth client and one refresh token for every Google API the job calls as the
owner's Google user: the Drive upload and the Gmail send.

A refresh token carries every scope the user allowed at the consent (`hari-lari-drive auth-url`
asks for all of `SCOPES`). Each API builds its session with only its own scope: Google refuses
a refresh that asks for a scope the token does not have, so a token that was consented for
Drive alone keeps working for Drive, and email starts working after the one re-consent.
"""

from __future__ import annotations

from typing import Protocol

DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
SCOPES = [DRIVE_SCOPE, GMAIL_SEND_SCOPE]  # asked for at the consent
TOKEN_URI = "https://oauth2.googleapis.com/token"


class Session(Protocol):
    """Anything with a `requests`-style `.request(method, url, ...)`: the tests need no
    network."""

    def request(self, method: str, url: str, **kwargs): ...


def google_session(
    client_id: str, client_secret: str, refresh_token: str, scopes: list[str]
) -> Session:
    """A session that acts as the Google user who gave consent. The access token is refreshed
    from the refresh token as needed."""
    from google.auth.transport.requests import AuthorizedSession  # needs the `gcp` extra
    from google.oauth2.credentials import Credentials

    credentials = Credentials(
        None,
        refresh_token=refresh_token,
        token_uri=TOKEN_URI,
        client_id=client_id,
        client_secret=client_secret,
        scopes=scopes,
    )
    return AuthorizedSession(credentials)
