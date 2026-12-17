"""Endpoint-local sharing policy. Never serialize it in display descriptions."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class SourceBinding:
    key: str
    co2: str
    window: str
    closed: str = "off"
    open: str = "on"


@dataclass(frozen=True)
class EndpointPolicy:
    enabled: bool = False
    reader_user_ids: tuple[str, ...] = ()
    sources: tuple[SourceBinding, ...] = ()


def validate_memory(value):
    if (
        not isinstance(value, dict)
        or value.keys() - EndpointPolicy.__annotations__.keys()
    ):
        raise ValueError("Invalid Home Memory settings")
    for key in ("enabled",):
        if type(value.get(key, False)) is not bool:
            raise ValueError("Expected boolean")
    readers = value.get("reader_user_ids", [])
    sources = value.get("sources", [])
    if not isinstance(readers, list) or not all(
        isinstance(x, str) and x.strip() for x in readers
    ):
        raise ValueError("Expected user IDs")
    if not isinstance(sources, list):
        raise ValueError("Expected source bindings")
    for row in sources:
        if (
            not isinstance(row, dict)
            or row.keys() - SourceBinding.__annotations__.keys()
            or not all(isinstance(x, str) and x.strip() for x in row.values())
            or not re.fullmatch(r"[a-z0-9_]{1,64}", row.get("key", ""))
            or not re.fullmatch(r"sensor[.][a-z0-9_]+", row.get("co2", ""))
            or not re.fullmatch(
                r"(binary_sensor|sensor)[.][a-z0-9_]+", row.get("window", "")
            )
        ):
            raise ValueError("Invalid memory binding")
        item = SourceBinding(**row)
        if (
            item.co2 == item.window
            or item.closed == item.open
            or {item.closed, item.open} & {"unknown", "unavailable"}
        ):
            raise ValueError("Ambiguous memory binding")
    return value


def normalize(endpoints):
    policies, keys, pairs = {}, {}, {}
    for endpoint in endpoints:
        cfg = validate_memory(endpoint.get("home_memory", {}))
        name = endpoint["id"]
        if not cfg.get("enabled"):
            policies[name] = EndpointPolicy()
            continue
        bindings = tuple(SourceBinding(**x) for x in cfg.get("sources", []))
        if not bindings:
            raise ValueError("Specify a CO2 and window pair")
        seen = set()
        for item in bindings:
            if (
                item.key in seen
                or keys.setdefault(item.key, item) != item
                or pairs.setdefault((item.co2, item.window), item.key) != item.key
            ):
                raise ValueError("Ambiguous Home Memory binding")
            seen.add(item.key)
        policies[name] = EndpointPolicy(
            True,
            tuple(cfg.get("reader_user_ids", [])),
            bindings,
        )
    return policies
