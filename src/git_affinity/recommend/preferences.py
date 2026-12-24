"""Saved recommendation preferences and profile corrections (`user_preferences`, 0010/0014)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

MAX_INTERESTS_CHARS = 300
MAX_LANGUAGES, MAX_LANGUAGE_CHARS = 8, 40
MAX_TOPICS, MAX_TOPIC_CHARS = 12, 50
MAX_ADDED_INTERESTS, MAX_ADDED_INTEREST_CHARS = 12, 50
MAX_LEARNING_GOALS, MAX_LEARNING_GOAL_CHARS = 12, 60
MAX_DECLARED_SKILLS, MAX_DECLARED_SKILL_CHARS = 12, 40
MAX_DISMISSED_TOPICS, MAX_DISMISSED_TOPIC_CHARS = 20, 50

_Language = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_LANGUAGE_CHARS)]
_Topic = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_TOPIC_CHARS)]
_AddedInterest = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=MAX_ADDED_INTEREST_CHARS)
]
_Goal = Annotated[str, StringConstraints(strip_whitespace=True, max_length=MAX_LEARNING_GOAL_CHARS)]
_Skill = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=MAX_DECLARED_SKILL_CHARS)
]
_Dismissed = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=MAX_DISMISSED_TOPIC_CHARS)
]


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if any(ord(ch) < 32 for ch in value):
            raise ValueError("control characters are not allowed")
        if value and value.casefold() not in seen:
            seen.add(value.casefold())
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
    added_interests: Annotated[list[_AddedInterest], Field(max_length=MAX_ADDED_INTERESTS)] = Field(
        default_factory=list
    )
    learning_goals: Annotated[list[_Goal], Field(max_length=MAX_LEARNING_GOALS)] = Field(
        default_factory=list
    )
    declared_skills: Annotated[list[_Skill], Field(max_length=MAX_DECLARED_SKILLS)] = Field(
        default_factory=list
    )
    dismissed_topics: Annotated[list[_Dismissed], Field(max_length=MAX_DISMISSED_TOPICS)] = Field(
        default_factory=list
    )
    corrections_version: int = Field(default=0, ge=0)

    @field_validator("interests")
    @classmethod
    def _clean_interests(cls, value: str) -> str:
        if any(ord(ch) < 32 and ch not in ("\n", "\t") for ch in value):
            raise ValueError("control characters are not allowed")
        return value

    @field_validator(
        "languages",
        "topics",
        "added_interests",
        "learning_goals",
        "declared_skills",
        "dismissed_topics",
    )
    @classmethod
    def _clean(cls, values: list[str]) -> list[str]:
        return _dedupe(values)

    @property
    def empty(self) -> bool:
        return (
            not self.interests
            and not self.languages
            and not self.topics
            and not self.added_interests
            and not self.learning_goals
            and not self.declared_skills
        )


def _row_to_prefs(row: Sequence[Any]) -> Preferences:
    return Preferences(
        interests=row[0],
        languages=list(row[1]),
        topics=list(row[2]),
        added_interests=list(row[3]),
        learning_goals=list(row[4]),
        declared_skills=list(row[5]),
        dismissed_topics=list(row[6]),
        corrections_version=int(row[7]),
    )


async def load_preferences(engine: AsyncEngine, github_id: int) -> Preferences | None:
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT interests, languages, topics, added_interests, learning_goals, "
                    "declared_skills, dismissed_topics, corrections_version "
                    "FROM user_preferences WHERE github_id = :id"
                ),
                {"id": github_id},
            )
        ).first()
    return None if row is None else _row_to_prefs(row)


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
                    "(github_id, login, interests, languages, topics, added_interests, "
                    "learning_goals, declared_skills, dismissed_topics, corrections_version, "
                    "updated_at) "
                    "VALUES (:id, :login, :interests, :languages, :topics, :added_interests, "
                    ":learning_goals, :declared_skills, :dismissed_topics, 1, now()) "
                    "ON CONFLICT (github_id) DO UPDATE SET login = EXCLUDED.login, "
                    "interests = EXCLUDED.interests, languages = EXCLUDED.languages, "
                    "topics = EXCLUDED.topics, added_interests = EXCLUDED.added_interests, "
                    "learning_goals = EXCLUDED.learning_goals, "
                    "declared_skills = EXCLUDED.declared_skills, "
                    "dismissed_topics = EXCLUDED.dismissed_topics, "
                    "corrections_version = user_preferences.corrections_version + 1, "
                    "updated_at = now() "
                    "RETURNING interests, languages, topics, added_interests, learning_goals, "
                    "declared_skills, dismissed_topics, corrections_version"
                ),
                {
                    "id": github_id,
                    "login": login,
                    "interests": prefs.interests,
                    "languages": prefs.languages,
                    "topics": prefs.topics,
                    "added_interests": prefs.added_interests,
                    "learning_goals": prefs.learning_goals,
                    "declared_skills": prefs.declared_skills,
                    "dismissed_topics": prefs.dismissed_topics,
                },
            )
        ).one()
    return _row_to_prefs(row)
