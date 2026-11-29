"""LinkStore: a thread-safe in-memory store for shortened URLs."""

import secrets
import string
import threading

_ALPHABET = string.ascii_letters + string.digits


class LinkStore:
    def __init__(self, code_length: int = 7) -> None:
        self._links: dict[str, str] = {}
        self._lock = threading.Lock()
        self._code_length = code_length

    def create(self, url: str) -> str:
        with self._lock:
            while True:
                code = "".join(secrets.choice(_ALPHABET) for _ in range(self._code_length))
                if code not in self._links:
                    self._links[code] = url
                    return code

    def get(self, code: str) -> str | None:
        return self._links.get(code)

    def count(self) -> int:
        return len(self._links)
