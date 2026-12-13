"""Saved recommendation preferences of signed-in users (`user_preferences`, 0010)."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

MAX_INTERESTS_CHARS = 300
MAX_LANGUAGES, MAX_LANGUAGE_CHARS = 8, 40
MAX_TOPICS, MAX_TOPIC_CHARS = 12, 50

_Language = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_LANGUAGE_CHARS)]
_Topic = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_TOPIC_CHARS)]


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value and value.lower() not in seen:
            seen.add(value.lower())
            out.append(value)
    return out


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interests: Annotated[
        str, StringConstraints(strip_whitespace=True, max_length=MAX_INTERESTS_CHARS)
    ] = ""
    languages: Annotated[list[_Language], Field(max_length=MAX_LANGUAGES)] = Field(
        default_factory=list
    )
    topics: Annotated[list[_Topic], Field(max_length=MAX_TOPICS)] = Field(default_factory=list)

    @field_validator("languages", "topics")
    @classmethod
    def _clean(cls, values: list[str]) -> list[str]:
        return _dedupe(values)

    @property
    def empty(self) -> bool:
        return not self.interests and not self.languages and not self.topics


async def load_preferences(engine: AsyncEngine, github_id: int) -> Preferences | None:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT interests, languages, topics FROM user_preferences "
                    "WHERE github_id = :id"
                ),
                {"id": github_id},
            )
        ).first()
    if row is None:
        return None
    return Preferences(interests=row[0], languages=list(row[1]), topics=list(row[2]))


async def save_preferences(
    engine: AsyncEngine, github_id: int, login: str, prefs: Preferences
) -> Preferences:
    from git_affinity.db.sessions import guard_write

    async with engine.begin() as conn:
        await guard_write(conn)
        row = (
            await conn.execute(
                text(
                    "INSERT INTO user_preferences "
                    "(github_id, login, interests, languages, topics, updated_at) "
                    "VALUES (:id, :login, :interests, :languages, :topics, now()) "
                    "ON CONFLICT (github_id) DO UPDATE SET login = EXCLUDED.login, "
                    "interests = EXCLUDED.interests, languages = EXCLUDED.languages, "
                    "topics = EXCLUDED.topics, updated_at = now() "
                    "RETURNING interests, languages, topics"
                ),
                {
                    "id": github_id,
                    "login": login,
                    "interests": prefs.interests,
                    "languages": prefs.languages,
                    "topics": prefs.topics,
                },
            )
        ).one()
    return Preferences(interests=row[0], languages=list(row[1]), topics=list(row[2]))
