"""Client for the NHL's public APIs, returning parsed models."""

from ..models.player import PlayerStats
from ..models.team import TeamStats
from ..utility import exponential_backoff_request

SCHEDULE_URL = "https://api-web.nhle.com/v1/schedule/{date}"
SCORE_URL = "https://api-web.nhle.com/v1/score/{date}"
ROSTER_URL = "https://api-web.nhle.com/v1/roster/{team_abbr}/current"
PLAYER_LANDING_URL = "https://api-web.nhle.com/v1/player/{player_id}/landing"
# Since 2026-12-17 the stats REST API rejects a bare ``seasonId=X`` filter
# ("Unsupported request (SEASON)"). It now wants the season as a range in
# cayenneExp plus explicit sort, isAggregate/isGame and pagination params;
# leaving any of them out is a 400 ("PARAM"). limit=50 covers all 32 teams.
TEAM_STATS_QUERY = (
    "?isAggregate=false&isGame=false&start=0&limit=50"
    "&sort=%5B%7B%22property%22:%22teamId%22,%22direction%22:%22ASC%22%7D%5D"
    "&cayenneExp=gameTypeId=2%20and%20seasonId%3C%3D{season}%20and%20seasonId%3E%3D{season}"
)
TEAM_SUMMARY_URL = "https://api.nhle.com/stats/rest/en/team/summary" + TEAM_STATS_QUERY
TEAM_PENALTY_KILL_URL = (
    "https://api.nhle.com/stats/rest/en/team/penaltykilltime" + TEAM_STATS_QUERY
)


class NHLClient:
    """Parses NHL API responses into models with a per-season payload cache."""

    def __init__(self):
        self._team_summary = {}
        self._team_penalty_kill = {}

    def get_schedule(self, date):
        return exponential_backoff_request(SCHEDULE_URL.format(date=date))

    def get_score(self, date):
        return exponential_backoff_request(SCORE_URL.format(date=date))

    def get_roster(self, team_abbr):
        return exponential_backoff_request(ROSTER_URL.format(team_abbr=team_abbr))

    def get_player_landing(self, player_id):
        return exponential_backoff_request(
            PLAYER_LANDING_URL.format(player_id=player_id)
        )

    def get_player_stats(self, player_id, years=3) -> PlayerStats:
        return PlayerStats.from_landing_payload(
            self.get_player_landing(player_id), years=years
        )

    def get_team_summary(self, season):
        if season not in self._team_summary:
            self._team_summary[season] = exponential_backoff_request(
                TEAM_SUMMARY_URL.format(season=season)
            )
        return self._team_summary[season]

    def get_team_penalty_kill(self, season):
        if season not in self._team_penalty_kill:
            self._team_penalty_kill[season] = exponential_backoff_request(
                TEAM_PENALTY_KILL_URL.format(season=season)
            )
        return self._team_penalty_kill[season]

    def get_team_stats(self, season, team_id, opponent_id) -> TeamStats:
        return TeamStats.from_payloads(
            self.get_team_summary(season),
            self.get_team_penalty_kill(season),
            team_id,
            opponent_id,
        )
