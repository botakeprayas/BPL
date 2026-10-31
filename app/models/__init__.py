"""Importing this package registers every table on Base.metadata (needed by Alembic and tests)."""
from app.models.audit import AuditLog
from app.models.ball import Ball
from app.models.base import Base
from app.models.innings import Innings
from app.models.match import Match, MatchPlayer
from app.models.membership import TeamMembership
from app.models.player import Player
from app.models.ruleset import RuleSet
from app.models.season import Season
from app.models.team import Team

__all__ = [
    "AuditLog",
    "Ball",
    "Base",
    "Innings",
    "Match",
    "MatchPlayer",
    "Player",
    "RuleSet",
    "Season",
    "Team",
    "TeamMembership",
]
