"""The optional heavier PII engine for ``burst.pii_redaction: engine`` (optional extra ``pii``).

Never imported by the core: ``modelsaar.pii.load_engine`` imports this module on first use, and only when a
request escalated to a cloud deployment is redacted in ``engine`` mode. Without the ``pii`` extra the import
fails and the gateway either refuses the dispatch (``require_redaction: true``) or falls back to ``builtin``.

The engine uses Presidio's analyzer (``presidio-analyzer``) for detection and replaces each detected span with
``[REDACTED:<entity type>]`` itself. Presidio also needs a spaCy language model installed separately (see its
documentation). Running it is NOT RUN in this repository's tests: the ``pii`` extra is not installed here, and
the tests use a fake engine module through the same interface.
"""

from __future__ import annotations

from presidio_analyzer import AnalyzerEngine  # the `pii` extra


class PresidioEngine:
    name = "presidio"

    def __init__(self, language: str = "en") -> None:
        self._analyzer = AnalyzerEngine()
        self._language = language

    def redact(self, text: str) -> tuple[str, dict[str, int]]:
        results = self._analyzer.analyze(text=text, language=self._language)
        # Keep non-overlapping spans, preferring the higher score, then the longer span.
        chosen: list = []
        for r in sorted(results, key=lambda r: (-r.score, -(r.end - r.start), r.start)):
            if all(r.end <= c.start or r.start >= c.end for c in chosen):
                chosen.append(r)
        counts: dict[str, int] = {}
        out = text
        for r in sorted(chosen, key=lambda r: r.start, reverse=True):
            kind = str(r.entity_type).lower()
            counts[kind] = counts.get(kind, 0) + 1
            out = out[: r.start] + f"[REDACTED:{kind}]" + out[r.end :]
        return out, counts


def create() -> PresidioEngine:
    return PresidioEngine()
