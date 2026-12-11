"""Placeholder for the ``parse`` job type until task 4 (RFP parsing) provides the real handler.

It fails on purpose rather than report a parse that did not happen. The upload route can then
enqueue a parse job today, and the job shows FAILED with this message until task 4 replaces it.
"""
from typing import Any


class ParseNotImplemented(RuntimeError):
    pass


class PlaceholderParseHandler:
    def total(self, payload: dict[str, Any]) -> int:
        return 1

    def process_item(self, index: int, payload: dict[str, Any]) -> None:
        raise ParseNotImplemented("RFP parsing is not implemented yet (task 4)")
