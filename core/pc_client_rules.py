"""PC client identities: discovery evidence is not execution authorization."""
from dataclasses import dataclass


@dataclass(frozen=True)
class PcClientRule:
    key: str
    executable: str
    window_title: str | None
    admitted: bool


PC_CLIENTS = (
    PcClientRule("stove", "epicseven.exe", "第七史诗", True),
    PcClientRule("steam_candidate", "epicseven_steam.exe", None, False),
)


def client_rule(process: str) -> PcClientRule | None:
    return next((rule for rule in PC_CLIENTS if rule.executable == process.casefold()), None)


def admitted_window(process: str, title: str) -> bool:
    rule = client_rule(process)
    return bool(rule and rule.admitted and rule.window_title == title)
