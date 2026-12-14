"""the situation's local time tells the season where the user is, from the hemisphere of their timezone's place
(clock.southern_hemisphere), so a December in New Zealand is summer"""
from datetime import datetime
from zoneinfo import ZoneInfo

from app.utils import clock
from app.utils.prompt_compiler import PromptCompiler


def test_the_hemisphere_comes_from_the_timezones_place():
    assert clock.southern_hemisphere(ZoneInfo("Pacific/Auckland")) is True
    assert clock.southern_hemisphere(ZoneInfo("Australia/Sydney")) is True
    assert clock.southern_hemisphere(ZoneInfo("America/Sao_Paulo")) is True
    assert clock.southern_hemisphere(ZoneInfo("Europe/Berlin")) is False
    assert clock.southern_hemisphere(ZoneInfo("UTC")) is None
    assert clock.southern_hemisphere(ZoneInfo("Etc/GMT-12")) is None


def test_the_season_is_the_months_in_that_hemisphere():
    assert clock.season(datetime(2026, 12, 14), southern=True) == "summer"
    assert clock.season(datetime(2026, 12, 14), southern=False) == "winter"
    assert clock.season(datetime(2026, 4, 1), southern=True) == "autumn"
    assert clock.season(datetime(2026, 4, 1), southern=False) == "spring"
    assert clock.season(datetime(2026, 7, 1), southern=True) == "winter"
    assert clock.season(datetime(2026, 10, 1), southern=False) == "autumn"


def test_the_local_time_in_the_situation_names_the_season():
    auckland = PromptCompiler.date_time(ZoneInfo("Pacific/Auckland"))
    month = datetime.now(ZoneInfo("Pacific/Auckland"))
    assert auckland.startswith("Local time right now: ")
    assert auckland.endswith(f", it is {clock.season(month, True)} in the southern hemisphere")
    berlin = PromptCompiler.date_time(ZoneInfo("Europe/Berlin"))
    assert berlin.endswith("in the northern hemisphere")
    assert "hemisphere" not in PromptCompiler.date_time(ZoneInfo("UTC"))      # no place: no season
