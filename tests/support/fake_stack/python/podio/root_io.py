"""The writer of the fake ``podio``: writes what its reader reads."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class Writer:
    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self.path.touch(exist_ok=False)
        self.data: dict[str, Any] = {"events": []}

    def write_frame(self, frame: Any, category: str) -> None:
        if category == "events":
            self.data["events"].append([hit.cell for hit in frame.hits])
            if len(frame.names) > 1:
                self.data["others"] = list(frame.names[1:])
        else:
            self.data["compact"] = frame.compact

    def finish(self) -> None:
        if self.data.get("compact") == "full":
            raise OSError("No space left on device")
        self.path.write_text(json.dumps(self.data), encoding="utf-8")
