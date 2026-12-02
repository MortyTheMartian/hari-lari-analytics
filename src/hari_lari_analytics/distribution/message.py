"""The channel-neutral message and the two protocols that deliver it (docs/architecture.md,
"Delivery").

A **channel** receives messages (Telegram, later email); a **sink** receives files and returns a
link (Drive). `distribution` knows nothing about reports: `orchestration` turns a report's
outputs into a `Message`, and the router (`router.py`) resolves an audience to its endpoints.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Protocol

PLACEHOLDER = re.compile(r"\{\{\s*([a-z_][a-z0-9_]*)\s*\}\}")


@dataclass(frozen=True)
class Message:
    """What a channel sends: text, at most one image, documents, and the links of the sinks."""

    text: str = ""  # plain text; may hold link placeholders such as `{{ files_url }}`
    image: Path | None = None
    documents: tuple[Path, ...] = ()
    links: Mapping[str, str] = field(default_factory=dict)  # placeholder name -> URL

    def filled(self) -> Message:
        """The message with its links in the text. A line that holds a placeholder without a
        link (the sink failed, or there is none) is left out, so no message shows a bare
        placeholder."""
        return replace(self, text=fill_links(self.text, self.links), links={})

    @property
    def file_names(self) -> list[str]:
        """The names of the files this message sends, image first."""
        files = [self.image] if self.image is not None else []
        return [p.name for p in (*files, *self.documents)]


def fill_links(text: str, links: Mapping[str, str]) -> str:
    """The text with each `{{ name }}` replaced by `links[name]`; lines with a missing link go."""
    lines = text.split("\n")
    kept = [line for line in lines if all(n in links for n in PLACEHOLDER.findall(line))]
    filled = "\n".join(PLACEHOLDER.sub(lambda m: links[m.group(1)], line) for line in kept)
    return filled.strip("\n") if len(kept) < len(lines) else filled


class SendError(RuntimeError):
    """A send that failed. `sent` holds the ids of the messages that did go out before it, so
    the ledger records what a chat got. `cause` is the error of the provider."""

    def __init__(self, cause: BaseException, sent: Sequence[str] = ()) -> None:
        super().__init__(str(cause) or type(cause).__name__)
        self.cause = cause
        self.sent = list(sent)


class Channel(Protocol):
    """Receives messages: Telegram, later email."""

    def send(self, address: str, message: Message) -> list[str]:
        """Send the message (its text already filled) to the address; returns the provider's
        message ids. Raises `SendError` when it fails part-way."""
        ...


class Sink(Protocol):
    """Receives files and returns a link: Drive."""

    def publish(self, address: str, name: str, files: Sequence[Path]) -> str:
        """Put the files in a place called `name` at the address; returns the link to it."""
        ...
