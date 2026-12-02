"""The router: names in, channels and sinks out (docs/architecture.md, "Delivery").

`project.yml` says which endpoints exist and which audience lists which; the router turns an
endpoint name into its kind (Telegram, Drive), reads its address (a chat id, a folder id) and
hands the message or the files to the module of that kind. The modules are built on first use,
so a dry run needs no credential. `orchestration` decides what is sent, and when.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path

from hari_lari_analytics.core.project import Endpoint, Project, project
from hari_lari_analytics.distribution.message import Channel, Message, Sink
from hari_lari_analytics.distribution.notices import scrub


class MissingAddress(RuntimeError):
    """An endpoint has no address (its variable or secret is empty)."""


class Router:
    """`channels` and `sinks` map a kind to a factory; `address` reads the address of an
    endpoint (its name, its definition) and returns None when there is none."""

    def __init__(
        self,
        channels: Mapping[str, Callable[[], Channel]],
        sinks: Mapping[str, Callable[[], Sink]],
        address: Callable[[str, Endpoint], str | None],
    ) -> None:
        self._factories: dict[str, Callable[[], object]] = {**channels, **sinks}
        self._built: dict[str, object] = {}
        self._address = address

    @property
    def settings(self) -> Project:
        return project()

    def endpoint(self, name: str) -> Endpoint:
        return self.settings.endpoints[name]

    def _kind(self, name: str) -> object:
        kind = self.endpoint(name).kind
        if kind not in self._built:
            if kind not in self._factories:
                raise MissingAddress(f"no module delivers to the kind {kind} (endpoint {name})")
            self._built[kind] = self._factories[kind]()
        return self._built[kind]

    def address(self, name: str) -> str | None:
        return self._address(name, self.endpoint(name))

    def _required_address(self, name: str) -> str:
        address = self.address(name)
        if not address:
            env = self.endpoint(name).env
            raise MissingAddress(f"the endpoint {name} has no address ({env} is not set)")
        return address

    def send(self, name: str, message: Message) -> list[str]:
        """Send the message to a message endpoint; its links are filled into the text first.
        Returns the provider's message ids."""
        channel: Channel = self._kind(name)  # type: ignore[assignment]
        return channel.send(self._required_address(name), message.filled())

    def publish(self, name: str, folder: str, files: Sequence[Path]) -> str:
        """Put the files in a place called `folder` at a sink; returns the link to it."""
        sink: Sink = self._kind(name)  # type: ignore[assignment]
        return sink.publish(self._required_address(name), folder, files)

    def notify(self, audiences: str | Iterable[str], text: str) -> bool:
        """A text-only message to the message endpoints of the audiences (an alert, a notice).
        Never raises: it must not hide the real error. Returns whether every chat got it."""
        names = [audiences] if isinstance(audiences, str) else list(audiences)
        delivered = True
        for endpoint in self.settings.message_endpoints(names):
            try:
                self.send(endpoint, Message(text=scrub(text)))
            except Exception:  # noqa: BLE001
                delivered = False
        return delivered
