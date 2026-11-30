"""Phase C (plan t21, D32 to D34): the message, the Telegram channel, the Drive sink, the router,
and a delivery through a fake channel that must receive exactly what the old code sent."""

from __future__ import annotations

import pytest

from hari_lari_analytics.core.project import project
from hari_lari_analytics.core.store import LocalStore
from hari_lari_analytics.distribution.drive import DriveSink
from hari_lari_analytics.distribution.message import Message, SendError, fill_links
from hari_lari_analytics.distribution.router import MissingAddress, Router
from hari_lari_analytics.distribution.telegram import TelegramChannel, TelegramError
from hari_lari_analytics.orchestration.ledger import delivered_targets, read_records

from .fakes import ADMIN, GROUP, DriveSession, FakeChannel, FakeSink, Telegram
from .test_report_run import ANCHOR, TRACER, Env, report

ADDRESSES = {"group": GROUP, "admin": ADMIN, "drive": "root"}


def fake_env(tmp_path, *, channel=None, sink=None, **settings) -> Env:
    """The job environment of test_report_run, with a fake channel and sink instead of the
    Telegram and Drive fakes."""
    env = Env(tmp_path, **settings)
    env.channel, env.sink = channel or FakeChannel(), sink or FakeSink()
    env.services.router = Router(
        {"telegram": lambda: env.channel},
        {"drive": lambda: env.sink},
        lambda name, endpoint: ADDRESSES[name],
    )
    return env


# --- the message ----------------------------------------------------------------------------------


def test_links_are_filled_into_the_text():
    text = "Net sales\nFiles: {{ files_url }}\nDone"
    assert fill_links(text, {"files_url": "https://x/1"}) == "Net sales\nFiles: https://x/1\nDone"
    assert fill_links("{{files_url}}", {"files_url": "u"}) == "u"


def test_a_line_whose_link_is_missing_is_left_out_so_no_placeholder_is_sent():
    text = "Net sales: 1\n\nPDF: {{ files_url }}\nDone"
    assert fill_links(text, {}) == "Net sales: 1\n\nDone"
    assert fill_links("Net sales\n\nPDF: {{ files_url }}", {}) == "Net sales"
    assert fill_links("no placeholder\n", {}) == "no placeholder\n"  # untouched


def test_filled_keeps_the_files_and_drops_the_links(tmp_path):
    cover = tmp_path / "cover.png"
    message = Message("a {{ files_url }}", image=cover, links={"files_url": "u"}).filled()
    assert (message.text, message.image, message.links) == ("a u", cover, {})
    both = Message(image=cover, documents=(tmp_path / "a.pdf",))
    assert both.file_names == ["cover.png", "a.pdf"]


# --- the Telegram channel -------------------------------------------------------------------------


@pytest.fixture
def files(tmp_path):
    cover, pdf, xlsx = tmp_path / "cover.png", tmp_path / "r.pdf", tmp_path / "r.xlsx"
    for path in (cover, pdf, xlsx):
        path.write_bytes(b"data")
    return cover, pdf, xlsx


def test_telegram_sends_the_image_with_the_text_as_its_caption_then_each_document(files):
    cover, pdf, xlsx = files
    telegram = Telegram()
    ids = TelegramChannel(telegram.client).send(GROUP, Message("caption", cover, (pdf, xlsx)))
    assert telegram.sent(GROUP) == ["sendPhoto", "sendDocument", "sendDocument"]
    assert "caption" in telegram.text(GROUP, "sendPhoto")
    assert ids == ["801", "802", "803"]  # the provider's ids, as text


def test_telegram_sends_the_text_with_the_first_document_when_there_is_no_image(files):
    _, pdf, xlsx = files
    telegram = Telegram()
    TelegramChannel(telegram.client).send(GROUP, Message("caption", None, (pdf, xlsx)))
    assert telegram.sent(GROUP) == ["sendDocument", "sendDocument"]
    assert "caption" in telegram.text(GROUP, "sendDocument")  # the first one, with the caption


def test_telegram_sends_text_alone_as_a_message(files):
    telegram = Telegram()
    assert TelegramChannel(telegram.client).send(ADMIN, Message("hello")) == ["801"]
    assert telegram.sent(ADMIN) == ["sendMessage"]


def test_a_telegram_send_that_fails_part_way_says_what_went_out(files):
    cover, pdf, _ = files
    telegram = Telegram(fail_on="sendDocument")
    with pytest.raises(SendError) as error:
        TelegramChannel(telegram.client).send(GROUP, Message("c", cover, (pdf,)))
    assert error.value.sent == ["801"] and isinstance(error.value.cause, TelegramError)
    assert "chat not found" in str(error.value)


# --- the Drive sink -------------------------------------------------------------------------------


def test_the_drive_sink_publishes_into_a_folder_of_that_name_and_returns_its_link(files):
    session = DriveSession()
    link = DriveSink(session).publish("root", "2026-10-13 (week 42)", [files[1], files[2]])
    assert link == "https://drive.google.com/drive/folders/id1"
    assert [m for m, _ in session.requests] == ["GET", "POST", "GET", "POST", "GET", "POST"]


# --- the router -----------------------------------------------------------------------------------


def router(channel=None, sink=None, **addresses) -> Router:
    return Router(
        {"telegram": lambda: channel or FakeChannel()},
        {"drive": lambda: sink or FakeSink()},
        lambda name, endpoint: {**ADDRESSES, **addresses}.get(name),
    )


def test_the_router_sends_to_the_address_of_the_endpoint_with_the_links_filled():
    channel = FakeChannel()
    ids = router(channel).send("group", Message("a {{ files_url }}", links={"files_url": "u"}))
    assert ids == ["m1"] and channel.sent == [(GROUP, Message("a u"))]


def test_the_router_builds_a_module_only_when_it_is_used():
    built = []
    r = Router(
        {"telegram": lambda: built.append("telegram") or FakeChannel()},
        {"drive": lambda: built.append("drive") or FakeSink()},
        lambda name, endpoint: "x",
    )
    assert built == []
    r.send("group", Message("a"))
    r.send("admin", Message("b"))
    assert built == ["telegram"]  # once for the kind


def test_an_endpoint_without_an_address_cannot_be_sent_to():
    with pytest.raises(MissingAddress, match="the endpoint group has no address"):
        router(group=None).send("group", Message("a"))
    assert router(drive=None).address("drive") is None


def test_notify_reaches_the_message_endpoints_of_an_audience_and_never_raises():
    channel = FakeChannel()
    assert router(channel).notify("admin", "⚠️ failed") is True
    assert channel.summary(ADMIN) == [(None, [], "⚠️ failed")]
    assert router(FakeChannel({ADMIN})).notify("admin", "x") is False
    assert router(group=None).notify("managers", "x") is False  # no address: still no raise
    assert FakeChannel().sent == []


def test_notify_scrubs_a_bot_token():
    channel = FakeChannel()
    router(channel).notify("admin", "boom 123456789:AAFakeTokenFakeTokenFakeTokenFake_12")
    assert "<token>" in channel.to(ADMIN)[0].text and "AAFake" not in channel.to(ADMIN)[0].text


# --- a delivery through a fake channel ------------------------------------------------------------


def test_the_fake_channel_gets_exactly_the_message_the_old_code_sent(tmp_path):
    """The old code sent the cover as a photo with the caption, then the PDF, to the group, and
    uploaded the PDF and the Excel lines to a week folder of Drive for the link in the caption."""
    env = fake_env(tmp_path)
    assert env.run() == 0
    assert env.sink.published == [
        ("root", "2026-10-13 (week 2026-W42)", ["tracer_2026-10-13.pdf", "tracer_2026-10-13.xlsx"])
    ]
    (image, documents, text) = env.channel.summary(GROUP)[0]
    assert (image, documents) == ("tracer_2026-10-13_overview.png", ["tracer_2026-10-13.pdf"])
    assert text.startswith("Tracer report, week 2026-W42\n")
    link = "https://files.example/root/2026-10-13_(week_2026-W42)"
    assert text.endswith(f"PDF and Excel lines: {link}")
    assert len(env.channel.sent) == 1 and env.channel.to(ADMIN) == []  # one message, no alert


def test_the_text_goes_without_the_link_line_when_the_sink_fails_and_the_admin_is_told(tmp_path):
    env = fake_env(tmp_path, sink=FakeSink(fail=True))
    assert env.run() == 0
    (_, _, text) = env.channel.summary(GROUP)[0]
    assert "PDF and Excel lines" not in text and "files_url" not in text
    assert "step publish failed" in env.channel.to(ADMIN)[0].text
    (record,) = [r for r in read_records(LocalStore(env.root)) if r.step == "report-tracer"]
    assert [(d.channel, d.target, d.status) for d in record.deliveries] == [
        ("drive", "drive", "failed"),
        ("telegram", "group", "ok"),
    ]


def test_a_sink_without_an_address_is_a_warning_and_the_text_goes_without_the_link(tmp_path):
    env = fake_env(tmp_path)
    env.services.router = router(env.channel, env.sink, drive=None)
    assert env.run() == 0
    assert env.sink.published == []
    assert "files_url" not in env.channel.summary(GROUP)[0][2]
    assert any("has no address" in e["message"] for e in env.log())
    assert env.channel.to(ADMIN) == []  # logged, like the missing folder id before


def test_the_ledger_names_the_endpoint_the_audience_and_the_message_ids(tmp_path):
    env = fake_env(tmp_path)
    env.run()
    (record,) = [r for r in read_records(LocalStore(env.root)) if r.step == "report-tracer"]
    drive, chat = record.deliveries
    assert (drive.channel, drive.target, drive.audience) == ("drive", "drive", "owners")
    assert drive.url == "https://files.example/root/2026-10-13_(week_2026-W42)"
    assert (chat.channel, chat.target, chat.audience) == ("telegram", "group", "owners")
    assert (chat.status, chat.message_ids) == ("ok", ["m1"])
    assert delivered_targets(LocalStore(env.root), "tracer", ANCHOR) == {"group"}


def test_to_an_audience_sends_to_its_chats_and_still_publishes_for_the_real_link(tmp_path):
    env = fake_env(tmp_path, to="admin")
    assert env.run() == 0
    assert env.channel.to(GROUP) == [] and len(env.channel.to(ADMIN)) == 1
    assert env.sink.published  # the sinks of the report's own audiences still publish
    assert "https://files.example/" in env.channel.to(ADMIN)[0].text
    assert not (env.root / "sent").exists()


def entries(*to) -> dict:
    return {**TRACER["deliver"], "to": list(to)}


def test_every_endpoint_is_tried_when_one_fails_and_the_rerun_sends_only_to_the_missing(tmp_path):
    two = report(deliver=entries(
        {"audience": "owners", "image": "overview", "text": "summary"},
        {"audience": "admin", "documents": ["pdf"]},
    ))  # fmt: skip
    env = fake_env(tmp_path, channel=FakeChannel({GROUP}))
    assert env.run(two) == 1
    assert [bool(m.documents) for m in env.channel.to(ADMIN)] == [True, False]  # its PDF, the alert
    assert "chat -100111 not found" in env.channel.to(ADMIN)[-1].text
    (record,) = [r for r in read_records(LocalStore(env.root)) if r.step == "report-tracer"]
    assert record.status == "failed" and "not found" in record.error
    chats = [(d.target, d.status) for d in record.deliveries if d.channel == "telegram"]
    assert chats == [("group", "failed"), ("admin", "ok")]
    assert not (env.root / "sent").exists()
    env.channel.fail_for.clear()
    env.channel.sent.clear()
    assert env.run(two) == 0
    assert [a for a, _ in env.channel.sent] == [GROUP]  # admin already had its message


def test_two_failing_endpoints_are_reported_together(tmp_path):
    two = report(deliver=entries(
        {"audience": "owners", "text": "summary"},
        {"audience": "admin", "documents": ["pdf"]},
    ))  # fmt: skip
    env = fake_env(tmp_path, channel=FakeChannel({GROUP, ADMIN}))
    assert env.run(two) == 1
    (record,) = [r for r in read_records(LocalStore(env.root)) if r.step == "report-tracer"]
    assert [d.status for d in record.deliveries if d.channel == "telegram"] == ["failed", "failed"]
    assert "group: RuntimeError" in record.error and "admin: RuntimeError" in record.error


def test_an_audience_list_sends_a_chat_in_two_audiences_one_message(tmp_path):
    both = report(deliver=entries(
        {"audience": ["owners", "managers"], "image": "overview", "text": "summary"},
    ))  # fmt: skip
    env = fake_env(tmp_path)
    assert env.run(both) == 0
    assert len(env.channel.to(GROUP)) == 1
    (chat,) = [
        d
        for r in read_records(LocalStore(env.root))
        for d in r.deliveries
        if d.channel == "telegram"
    ]
    assert chat.audience == "owners"  # the first audience of the entry that lists the chat


def test_a_failed_extraction_alerts_the_admin_audience_through_the_channel(tmp_path):
    env = fake_env(tmp_path)
    env.extract_error = RuntimeError("Moka is down")
    assert env.run() == 1
    assert "failed at step: extract" in env.channel.to(ADMIN)[0].text
    assert env.channel.to(GROUP) == []


def test_a_dry_run_builds_the_messages_and_sends_nothing(tmp_path):
    env = fake_env(tmp_path, dry_run=True)
    assert env.run() == 0
    assert env.channel.sent == [] and env.sink.published == []
    (record,) = [r for r in read_records(env.settings.store.child("dry-run")) if "tracer" in r.step]
    assert [(d.target, d.status) for d in record.deliveries] == [
        ("drive", "dry_run"),
        ("group", "dry_run"),
    ]


def test_the_endpoint_kinds_of_the_packaged_project_are_known_to_the_router():
    settings = project()
    kinds = {e.kind for e in settings.endpoints.values()}
    assert kinds == {"telegram", "drive"}
