"""Fakes of the outside world for the job tests: a Telegram transport and a Drive session that
record what they are sent, a fake channel and sink for the layer above them, and a Cloud Storage
client."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

from hari_lari_analytics.distribution.message import Message, SendError
from hari_lari_analytics.distribution.telegram import TelegramClient

TOKEN = "123456789:AAFakeTokenFakeTokenFakeTokenFake_12"
GROUP, ADMIN = "-100111", "999"


class Telegram:
    """A TelegramClient on a recording transport."""

    def __init__(self, fail_on: str | None = None):
        self.calls: list[tuple[str, str, bytes]] = []  # method, chat id, body
        self.fail_on = fail_on
        self.client = TelegramClient(TOKEN, transport=self._transport, sleep=lambda s: None)

    def _transport(self, url, body, headers, timeout):
        method = url.rsplit("/", 1)[-1]
        chat = re.search(rb'name="chat_id"\r\n\r\n(-?\d+)', body).group(1).decode()
        self.calls.append((method, chat, body))
        if method == self.fail_on:
            return 400, b'{"ok": false, "description": "Bad Request: chat not found"}'
        return 200, b'{"ok": true, "result": {"message_id": %d}}' % (800 + len(self.calls))

    def sent(self, chat: str) -> list[str]:
        return [m for m, c, _ in self.calls if c == chat]

    def text(self, chat: str, method: str) -> str:
        return next(b for m, c, b in self.calls if c == chat and m == method).decode("latin-1")


class FakeChannel:
    """A channel that records what it is sent: (address, message with its text filled)."""

    def __init__(self, fail_for: set[str] | None = None) -> None:
        self.sent: list[tuple[str, Message]] = []
        self.fail_for = fail_for or set()

    def send(self, address: str, message: Message) -> list[str]:
        if address in self.fail_for:
            raise SendError(RuntimeError(f"chat {address} not found"), [])
        self.sent.append((address, message))
        return [f"m{len(self.sent)}"]

    def to(self, address: str) -> list[Message]:
        return [m for a, m in self.sent if a == address]

    def summary(self, address: str) -> list[tuple[str | None, list[str], str]]:
        """Per message to the address: the image name, the document names and the text."""
        return [
            (m.image.name if m.image else None, [d.name for d in m.documents], m.text)
            for m in self.to(address)
        ]


class FakeSink:
    """A sink that records what it is asked to publish and answers with a link."""

    def __init__(self, fail: bool = False) -> None:
        self.published: list[tuple[str, str, list[str]]] = []  # address, name, file names
        self.fail = fail

    def publish(self, address: str, name: str, files: Sequence[Path]) -> str:
        if self.fail:
            raise RuntimeError("Drive is down")
        self.published.append((address, name, [f.name for f in files]))
        return f"https://files.example/{address}/{name.replace(' ', '_')}"


class DriveSession:
    def __init__(self, fail: bool = False):
        self.requests: list[tuple[str, str]] = []
        self.fail = fail
        self.ids = iter(range(1, 100))

    def request(self, method, url, **kwargs):
        self.requests.append((method, url))
        if self.fail:
            return Response(
                403, {"error": {"message": "Service Accounts do not have storage quota"}}
            )
        if method == "GET":
            return Response(200, {"files": []})
        return Response(200, {"id": f"id{next(self.ids)}"})


class Response:
    def __init__(self, status, payload):
        self.status_code, self._payload = status, payload

    def json(self):
        return self._payload


class GcsBlob:
    def __init__(self, bucket, name):
        self.bucket, self.name = bucket, name

    def exists(self):
        return self.name in self.bucket.objects

    def upload_from_string(self, text, content_type=None):
        self.bucket.objects[self.name] = text.encode() if isinstance(text, str) else text

    def upload_from_filename(self, path):
        self.bucket.objects[self.name] = Path(path).read_bytes()

    def download_as_text(self):
        return self.bucket.objects[self.name].decode()

    def download_to_filename(self, path):
        Path(path).write_bytes(self.bucket.objects[self.name])

    def delete(self):
        del self.bucket.objects[self.name]


class GcsBucket:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def blob(self, name):
        return GcsBlob(self, name)


class GcsClient:
    """A Cloud Storage client over dicts: `buckets[name].objects[key]` holds the bytes."""

    def __init__(self):
        self.buckets: dict[str, GcsBucket] = {}

    def bucket(self, name):
        return self.buckets.setdefault(name, GcsBucket())

    def list_blobs(self, bucket, prefix=None, max_results=None):
        names = sorted(n for n in self.bucket(bucket).objects if n.startswith(prefix or ""))
        return [GcsBlob(self.bucket(bucket), n) for n in names[:max_results]]
