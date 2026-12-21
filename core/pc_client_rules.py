"""PC client identities: discovery evidence is not execution authorization."""
from dataclasses import dataclass


@dataclass(frozen=True)
class PcClientRule:
    key: str
    executable: str
    window_titles: tuple[str, ...]


CHINESE_WINDOW_TITLES = ("第七史诗", "第七史詩")

PC_CLIENTS = (
    PcClientRule("stove", "epicseven.exe", CHINESE_WINDOW_TITLES),
    PcClientRule("steam", "epicseven_steam.exe", (*CHINESE_WINDOW_TITLES, "Epic Seven")),
)


def client_rule(process: str) -> PcClientRule | None:
    return next((rule for rule in PC_CLIENTS if rule.executable == process.casefold()), None)


def admitted_window(process: str, title: str) -> bool:
    rule = client_rule(process)
    return bool(rule and title in rule.window_titles)
