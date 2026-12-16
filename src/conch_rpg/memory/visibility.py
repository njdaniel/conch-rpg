"""Who may see a piece of campaign content.

Every read of campaign content takes an Audience, and the SQL filters by its
levels. There is no "fetch everything and let the model withhold it" path:
DM-only content is never read for a player audience, so it can never be put
into a player-facing prompt or reply (the "secrets barrier").
"""

from __future__ import annotations

from enum import Enum


class Audience(Enum):
    DM = "dm"
    PLAYERS = "players"

    @property
    def levels(self) -> tuple[str, ...]:
        return ("dm", "players") if self is Audience.DM else ("players",)

    def placeholders(self) -> str:
        return ",".join("?" for _ in self.levels)
