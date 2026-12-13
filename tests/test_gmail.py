"""Plan t23: the email channel. The message rendered as MIME, the Gmail channel on a fake
session, the endpoint kind in project.yml, and a whole report delivery to an email endpoint."""

from __future__ import annotations

import re
from email import message_from_bytes, policy

import pytest
import yaml

from hari_lari_analytics.core.project import parse_project, project, use_project
from hari_lari_analytics.distribution.gmail import (
    SEND_URL,
    GmailChannel,
    GmailError,
    addresses,
    describe,
    gmail_session,
    html_of,
    render,
    subject_of,
)
from hari_lari_analytics.distribution.gmail_cli import main as cli
from hari_lari_analytics.distribution.message import Message, SendError
from hari_lari_analytics.distribution.oauth import GMAIL_SEND_SCOPE
from hari_lari_analytics.distribution.router import Router
from hari_lari_analytics.distribution.telegram import TelegramChannel
from hari_lari_analytics.orchestration.ledger import delivered_targets, read_records

from .fakes import ADMIN, GROUP, FakeSink, Response
from .test_project import PACKAGED
from .test_report_run import Env, report

CAPTION = (
    "Hari Lari weekly · 5-11 Oct\n\nNet sales: IDR 1.2M (+5%)\nOrders: 120\n\nFiles: https://x/1"
)


@pytest.fixture
def files(tmp_path):
    cover, pdf, xlsx = tmp_path / "cover.png", tmp_path / "r.pdf", tmp_path / "r.xlsx"
    cover.write_bytes(b"\x89PNG-data")
    pdf.write_bytes(b"%PDF-data")
    xlsx.write_bytes(b"PK-data")
    return cover, pdf, xlsx


class GmailSession:
    """A Gmail API session that records the raw emails it is sent."""

    def __init__(self, *statuses: int):
        self.statuses = list(statuses)
        self.calls: list[dict] = []

    def request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        status = self.statuses.pop(0) if self.statuses else 200
        if status >= 300:
            return Response(status, {"error": {"message": f"fake error {status}"}})
        return Response(status, {"id": f"g{len(self.calls)}", "labelIds": ["SENT"]})

    def emails(self):
        return [message_from_bytes(c["data"], policy=policy.default) for c in self.calls]


# --- rendering ------------------------------------------------------------------------------------


def test_the_subject_is_the_first_line_of_the_text(files):
    assert subject_of(Message(CAPTION)) == "Hari Lari weekly · 5-11 Oct"
    assert subject_of(Message("\n\n  Headline  \nmore")) == "Headline"
    assert subject_of(Message("", documents=(files[1],))) == "r"
    assert subject_of(Message("")) == "Hari Lari"
    assert len(subject_of(Message("x" * 300))) == 120


def test_an_email_has_a_plain_and_an_html_body_an_inline_image_and_the_documents(files):
    cover, pdf, xlsx = files
    email = render(Message(CAPTION, cover, (pdf, xlsx)), "owner@example.com")
    assert email["To"] == "owner@example.com" and email["From"] is None  # Gmail adds the sender
    assert email["Subject"] == "Hari Lari weekly · 5-11 Oct"
    plain = email.get_body(preferencelist=("plain",)).get_content()
    assert "Net sales: IDR 1.2M (+5%)" in plain
    page = email.get_body(preferencelist=("html",)).get_content()
    cid = re.search(r'src="cid:([^"]+)"', page).group(1)
    related = [p for p in email.walk() if p.get_content_type() == "image/png"]
    assert [p["Content-ID"] for p in related] == [f"<{cid}>"]
    attachments = {a.get_filename(): a.get_content() for a in email.iter_attachments()}
    assert attachments["r.pdf"] == b"%PDF-data" and attachments["r.xlsx"] == b"PK-data"
    assert "cover.png" not in attachments  # the image is in the body, not an attachment


def test_the_html_escapes_the_text_and_links_the_addresses():
    page = html_of("Tom & <b>Jerry</b>\nsee https://files.example/a?b=1&c=2.\n\nsecond")
    assert "&lt;b&gt;Jerry&lt;/b&gt;" in page and "<b>" not in page
    assert (
        '<a href="https://files.example/a?b=1&amp;c=2">https://files.example/a?b=1&amp;c=2</a>.'
        in page
    )
    assert page.count("<p>") == 2 and "Tom &amp; &lt;b&gt;Jerry&lt;/b&gt;<br>see" in page


def test_a_text_without_image_or_documents_is_one_alternative_pair():
    email = render(Message("Low stock\nMilk: 2"), "a@b.co")
    assert email.get_content_type() == "multipart/alternative"
    assert [p.get_content_type() for p in email.iter_parts()] == ["text/plain", "text/html"]


def test_a_dry_run_shows_the_headers_the_parts_and_the_text(files):
    cover, pdf, _ = files
    shown = describe(render(Message(CAPTION, cover, (pdf,)), "owner@example.com"))
    assert shown.startswith("To: owner@example.com\nSubject: Hari Lari weekly · 5-11 Oct\n")
    assert "Parts: text/plain, text/html, image/png (cover.png), application/pdf (r.pdf)" in shown
    assert "Orders: 120" in shown


def test_addresses_are_split_and_checked():
    assert addresses("a@x.co, b@y.org;c@z.io") == ["a@x.co", "b@y.org", "c@z.io"]
    with pytest.raises(GmailError, match="not an email address: nope, a@b"):
        addresses("a@x.co nope a@b")
    with pytest.raises(GmailError, match="no address"):
        addresses("  ")
    with pytest.raises(GmailError, match="not an email address"):  # no header injection
        addresses("a@x.co\nBcc: evil@x.co")


# --- the channel ----------------------------------------------------------------------------------


def test_the_channel_sends_one_email_per_address_through_the_upload_endpoint(files):
    cover, pdf, _ = files
    session = GmailSession()
    ids = GmailChannel(session).send("a@x.co, b@y.org", Message(CAPTION, cover, (pdf,)))
    assert ids == ["g1", "g2"]
    first = session.calls[0]
    assert (first["method"], first["url"]) == ("POST", SEND_URL)
    assert first["params"] == {"uploadType": "media"}
    assert first["headers"] == {"Content-Type": "message/rfc822"}
    assert [e["To"] for e in session.emails()] == ["a@x.co", "b@y.org"]  # nobody sees the other


def test_a_busy_gmail_is_tried_again_and_a_refusal_is_not():
    waits: list[float] = []
    session = GmailSession(503, 429, 200)
    channel = GmailChannel(session, sleep=waits.append)
    assert channel.send("a@x.co", Message("hi")) == ["g3"] and waits == [1, 2]
    refused = GmailSession(403)
    with pytest.raises(SendError, match=r"failed \(403\): fake error 403") as error:
        GmailChannel(refused, sleep=waits.append).send("a@x.co", Message("hi"))
    assert len(refused.calls) == 1 and error.value.sent == []


def test_a_send_that_fails_part_way_says_which_emails_went_out():
    session = GmailSession(200, 400)
    with pytest.raises(SendError) as error:
        GmailChannel(session).send("a@x.co,b@y.org,c@z.io", Message("hi"))
    assert error.value.sent == ["g1"] and len(session.calls) == 2  # c@z.io was not tried


def test_a_bad_address_and_a_too_large_email_fail_before_anything_is_sent(tmp_path):
    session = GmailSession()
    with pytest.raises(SendError, match="not an email address: broken"):
        GmailChannel(session).send("broken", Message("hi"))
    big = tmp_path / "big.pdf"
    big.write_bytes(b"x" * (26 * 1024 * 1024))
    with pytest.raises(SendError, match="over Gmail's 25 MB limit"):
        GmailChannel(session).send("a@x.co", Message("hi", documents=(big,)))
    assert session.calls == []


def test_the_session_asks_for_the_send_scope_only():
    credentials = gmail_session("id", "secret", "refresh").credentials
    assert list(credentials.scopes) == [GMAIL_SEND_SCOPE]
    assert credentials.refresh_token == "refresh"


# --- the endpoint kind and a whole delivery -------------------------------------------------------


def project_with_email(**audiences):
    raw = yaml.safe_load(PACKAGED.read_text())
    raw["endpoints"]["owners_mail"] = {"email": "email-owners"}
    raw["audiences"] = {**raw["audiences"], **audiences}
    return parse_project(yaml.safe_dump(raw))


def test_an_email_endpoint_is_a_message_endpoint_that_reads_its_address_from_a_secret():
    settings = project_with_email(owners=["group", "owners_mail", "drive"])
    assert settings.endpoints["owners_mail"].kind == "email"
    assert settings.endpoints["owners_mail"].env == "EMAIL_OWNERS"
    assert settings.message_endpoints(["owners"]) == ["group", "owners_mail"]
    assert not settings.endpoints["owners_mail"].is_sink
    # alerts may go by email too: it is a message endpoint, so `admin` accepts it
    assert project_with_email(admin=["admin", "owners_mail"]).message_endpoints(["admin"]) == [
        "admin",
        "owners_mail",
    ]


def mail_env(tmp_path, gmail) -> Env:
    """The job environment of test_report_run with an email channel on a fake Gmail session."""
    env = Env(tmp_path)
    env.sink = FakeSink()
    addresses = {"group": GROUP, "admin": ADMIN, "drive": "root", "owners_mail": "me@example.com"}
    env.services.router = Router(
        {
            "telegram": lambda: TelegramChannel(env.telegram.client),
            "email": lambda: GmailChannel(gmail),
        },
        {"drive": lambda: env.sink},
        lambda name, endpoint: addresses[name],
    )
    return env


def test_a_report_reaches_an_email_endpoint_with_the_image_the_documents_and_the_link(tmp_path):
    settings = project_with_email(owners=["group", "owners_mail", "drive"])
    gmail = GmailSession()
    env = mail_env(tmp_path, gmail)
    with use_project(settings):
        assert env.run(report()) == 0
        (email,) = gmail.emails()
        assert email["To"] == "me@example.com" and "Tracer report" in email["Subject"]
        plain = email.get_body(preferencelist=("plain",)).get_content()
        assert "https://files.example/root/" in plain  # the link of the sink, filled in
        assert "{{" not in plain
        assert [a.get_filename() for a in email.iter_attachments()] == ["tracer_2026-10-13.pdf"]
        assert any(p.get_content_type() == "image/png" for p in email.walk())
        assert env.telegram.sent(GROUP) == ["sendPhoto", "sendDocument"]  # Telegram as before
        records = [r for r in read_records(env.settings.store) if r.step.startswith("report-")]
        mail = [d for r in records for d in r.deliveries if d.channel == "email"]
        assert [(d.target, d.audience, d.status, d.message_ids) for d in mail] == [
            ("owners_mail", "owners", "ok", ["g1"])
        ]
        assert {"group", "owners_mail"} <= delivered_targets(
            env.settings.store, "tracer", env.settings.anchor
        )
        # a second run is "already sent" for every endpoint: no second email
        assert env.run(report()) == 0
        assert len(gmail.calls) == 1


def test_a_failed_email_does_not_stop_the_chats_and_the_rerun_sends_only_the_email(tmp_path):
    settings = project_with_email(owners=["group", "owners_mail", "drive"])
    gmail = GmailSession(403)
    env = Env(tmp_path)
    env.sink = FakeSink()
    env.services.router = Router(
        {
            "telegram": lambda: __import__(
                "hari_lari_analytics.distribution.telegram", fromlist=["x"]
            ).TelegramChannel(env.telegram.client),
            "email": lambda: GmailChannel(gmail),
        },
        {"drive": lambda: env.sink},
        lambda name, endpoint: {
            "group": GROUP, "admin": ADMIN, "drive": "root", "owners_mail": "me@example.com",
        }[name],
    )  # fmt: skip
    with use_project(settings):
        assert env.run(report()) != 0
        assert env.telegram.sent(GROUP) == ["sendPhoto", "sendDocument"]  # the group got it
        assert len(gmail.calls) == 1
        assert env.run(report()) == 0  # the rerun skips the group and sends the email
        assert env.telegram.sent(GROUP) == ["sendPhoto", "sendDocument"] and len(gmail.calls) == 2


# --- the command line -----------------------------------------------------------------------------


def test_the_cli_dry_run_renders_the_email_and_writes_it_to_a_file(files, tmp_path, capsys):
    cover, pdf, _ = files
    eml = tmp_path / "out.eml"
    code = cli([
        "send", "--dry-run", "--to", "me@example.com", "--text", CAPTION,
        "--image", str(cover), "--doc", str(pdf), "--eml", str(eml),
    ])  # fmt: skip
    out = capsys.readouterr().out
    assert code == 0 and "Subject: Hari Lari weekly" in out and "nothing was sent" in out
    parsed = message_from_bytes(eml.read_bytes(), policy=policy.default)
    assert parsed["To"] == "me@example.com" and len(list(parsed.iter_attachments())) == 1


def test_the_cli_leaves_out_a_line_whose_link_it_cannot_fill(capsys):
    assert (
        cli(["send", "--dry-run", "--to", "me@example.com", "--text", "Head\nPDF: {{ files_url }}"])
        == 0
    )
    out = capsys.readouterr().out
    assert "{{" not in out and "Head" in out


def test_the_cli_refuses_a_missing_file_and_a_bad_address(files, capsys):
    assert cli(["send", "--dry-run", "--to", "me@example.com", "--doc", "/no/such.pdf"]) == 1
    assert "no such file" in capsys.readouterr().err
    assert cli(["send", "--dry-run", "--to", "nobody"]) == 1
    assert "not an email address" in capsys.readouterr().err


def test_the_default_project_has_no_email_endpoint_yet():
    # t23 is optional: nothing sends email until an audience asks and the secret exists
    assert all(e.kind != "email" for e in project().endpoints.values())
