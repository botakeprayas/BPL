"""Importing this package registers every table on Base.metadata (needed by Alembic and tests)."""
from app.models.audit import AuditLog,ScorerLock,ScoringRequest
from app.models.ball import Ball , ScorerLock,ScoringRequest
from app.models.base import Base,ScorerLock,ScoringRequest
from app.models.external_ref import ExternalRef,ScorerLock,ScoringRequest
from app.models.historical import HistoricalMatchSummary, HistoricalPlayerStat,ScorerLock,ScoringRequest
from app.models.innings import Innings,ScorerLock,ScoringRequest
from app.models.match import Match, MatchPlayer,ScorerLock,ScoringRequest
from app.models.membership import TeamMembership,ScorerLock,ScoringRequest
from app.models.player import Player,ScorerLock,ScoringRequest
from app.models.ruleset import RuleSet,ScorerLock,ScoringRequest
from app.models.scoring import ScorerLock, ScoringRequest
from app.models.season import Season
from app.models.team import Team

__all__ = [
    "AuditLog", "Ball", "Base", "ExternalRef", "HistoricalMatchSummary", "HistoricalPlayerStat",
    "Innings", "Match", "MatchPlayer", "Player", "RuleSet", "Season", "Team", "TeamMembership",
]