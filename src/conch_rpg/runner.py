"""The polling loop: backoff on errors, stop cleanly on SIGINT/SIGTERM."""

from __future__ import annotations

import logging
import signal
import threading
from types import FrameType

from conch_rpg.conch.client import ConchError
from conch_rpg.engine.bot import DMBot

log = logging.getLogger("conch_rpg.runner")

FATAL_CODES = {401, 403}
MAX_BACKOFF = 60.0


class Runner:
    def __init__(self, bot: DMBot, poll_interval: float) -> None:
        self.bot = bot
        self.poll_interval = poll_interval
        self.stop_event = threading.Event()

    def _on_signal(self, signum: int, frame: FrameType | None) -> None:
        log.info("signal %d: stopping after the current step", signum)
        self.stop_event.set()

    def install_signal_handlers(self) -> None:
        signal.signal(signal.SIGINT, self._on_signal)
        signal.signal(signal.SIGTERM, self._on_signal)

    def run(self) -> None:
        self.bot.start()
        log.info(
            "conch-rpg running as %s (#%d) in %d channel(s)",
            self.bot.me.name if self.bot.me else "?",
            self.bot.me.id if self.bot.me else 0,
            len(self.bot.channels),
        )
        backoff = self.poll_interval
        while not self.stop_event.is_set():
            try:
                self.bot.poll_once()
                backoff = self.poll_interval
                wait = self.poll_interval
            except ConchError as exc:
                if exc.status in FATAL_CODES:
                    log.error("conchd refused our credential (%s); stopping", exc.code)
                    raise
                backoff = min(MAX_BACKOFF, max(backoff * 2, self.poll_interval))
                wait = exc.retry_after if exc.retry_after else backoff
                log.warning("conchd error %s (%s); retrying in %.0fs", exc.status, exc.code, wait)
            self.stop_event.wait(wait)
        log.info("stopped")
