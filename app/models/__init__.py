"""Importing this package registers every table on Base.metadata (needed by Alembic and tests)."""
from app.models.audit import AuditLog
from app.models.ball import Ball
from app.models.base import Base
from app.models.external_ref import ExternalRef
from app.models.historical import HistoricalMatchSummary, HistoricalPlayerStat
from app.models.innings import Innings
from app.models.match import Match, MatchPlayer, ScorerAssignment
from app.models.membership import TeamMembership
from app.models.player import Player
from app.models.ruleset import RuleSet
from app.models.scoring import ScorerLock, ScoringRequest
from app.models.season import Season
from app.models.team import Team

__all__ = [
    "AuditLog",
    "Ball",
    "Base",
    "ExternalRef",
    "HistoricalMatchSummary",
    "HistoricalPlayerStat",
    "Innings",
    "Match",
    "MatchPlayer",
    "Player",
    "RuleSet",
    "ScorerLock",
    "ScoringRequest",
    "ScorerAssignment",
    "Season",
    "Team",
    "TeamMembership",
]