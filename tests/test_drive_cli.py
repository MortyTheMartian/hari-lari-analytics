import urllib.parse

import pytest

from hari_lari_analytics.distribution import drive, oauth
from hari_lari_analytics.distribution.drive_cli import (
    REDIRECT_URI,
    auth_url,
    code_from,
    missing_scopes,
)


def test_auth_url_asks_for_offline_access_and_the_drive_and_gmail_scopes():
    url = auth_url("abc.apps.googleusercontent.com")
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert query["client_id"] == ["abc.apps.googleusercontent.com"]
    assert query["redirect_uri"] == [REDIRECT_URI]
    assert query["access_type"] == ["offline"] and query["prompt"] == ["consent"]
    assert query["scope"] == [" ".join(oauth.SCOPES)]
    assert query["scope"][0].split() == [oauth.DRIVE_SCOPE, oauth.GMAIL_SEND_SCOPE]


def test_code_is_read_from_the_redirected_address():
    assert code_from(f"{REDIRECT_URI}/?code=4%2F0AbC&scope=x") == "4/0AbC"
    assert code_from("  4/0AbC \n") == "4/0AbC"


def test_a_refused_consent_is_explained():
    with pytest.raises(RuntimeError, match="access_denied"):
        code_from(f"{REDIRECT_URI}/?error=access_denied")
    with pytest.raises(RuntimeError, match="no .code="):
        code_from(f"{REDIRECT_URI}/?state=1")


def test_session_acts_with_the_refresh_token():
    session = drive.drive_session("id", "secret", "refresh")
    credentials = session.credentials
    assert credentials.refresh_token == "refresh" and credentials.client_id == "id"
    # Drive asks only for its own scope: a token from before the Gmail consent keeps working
    assert list(credentials.scopes) == [oauth.DRIVE_SCOPE]


def test_the_exchange_notices_a_scope_the_user_did_not_grant():
    both = {"scope": f"{oauth.DRIVE_SCOPE} {oauth.GMAIL_SEND_SCOPE} openid"}
    assert missing_scopes(both) == []
    assert missing_scopes({"scope": oauth.DRIVE_SCOPE}) == [oauth.GMAIL_SEND_SCOPE]
    assert missing_scopes({}) == oauth.SCOPES
