from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from collections.abc import Iterator
from typing import Any
import hashlib
import json


@dataclass(frozen=True)
class JsonlRecord:
    line_no: int
    raw: str
    data: dict[str, Any] | None
    parse_error: str | None = None

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.raw.encode("utf-8")).hexdigest()


def read_jsonl(path: Path) -> list[JsonlRecord]:
    records: list[JsonlRecord] = []
    records.extend(iter_jsonl(path))
    return records


def iter_jsonl(path: Path) -> Iterator[JsonlRecord]:
    with path.open("r", encoding="utf-8") as f:
        for idx, line in enumerate(f, start=1):
            raw = line.rstrip("\n")
            try:
                data = json.loads(raw) if raw else None
                if not isinstance(data, dict):
                    yield JsonlRecord(idx, raw, None, "row is not a JSON object")
                else:
                    yield JsonlRecord(idx, raw, data)
            except json.JSONDecodeError as exc:
                yield JsonlRecord(idx, raw, None, str(exc))


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
