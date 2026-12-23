"""A tiny tracer: what ran, for how long, with which arguments. Written as JSON lines."""
import json
import time
from contextlib import contextmanager
from pathlib import Path


class Trace:
    def __init__(self):
        self.spans: list[dict] = []

    @contextmanager
    def span(self, kind: str, **attrs):
        start = time.time()
        rec = {"kind": kind, **attrs}
        try:
            yield rec
        except Exception as e:
            rec["error"] = str(e)[:200]
            raise
        finally:
            rec["seconds"] = round(time.time() - start, 3)
            self.spans.append(rec)

    def event(self, kind: str, **attrs):
        self.spans.append({"kind": kind, "seconds": 0, **attrs})

    def save(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(s, default=str) for s in self.spans))
