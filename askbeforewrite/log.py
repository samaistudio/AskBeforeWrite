"""The log: one JSON line per event. Each line contains the fingerprint of the line before it."""

import hashlib
import json
import os
import threading
from datetime import datetime, timezone

START = "0" * 64


def canonical(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def fingerprint(text):
    return hashlib.sha256(text.encode()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class BrokenLog(Exception):
    pass


def check(path):
    """Read the whole log. Returns the entries or raises BrokenLog with the first bad line."""
    entries, previous = [], START
    if not os.path.exists(path):
        return entries
    with open(path, encoding="utf-8") as file:
        for number, line in enumerate(file, 1):
            try:
                entry = json.loads(line)
                claimed = entry.pop("fingerprint")
            except (ValueError, KeyError, AttributeError):
                raise BrokenLog(f"Line {number} cannot be read") from None
            if entry.get("number") != number:
                raise BrokenLog(f"Line {number} has the number {entry.get('number')}: a line is missing, added or moved")
            if entry.get("previous") != previous:
                raise BrokenLog(f"Line {number} does not fit the line before it")
            if fingerprint(canonical(entry)) != claimed:
                raise BrokenLog(f"Line {number} was changed after it was written")
            previous = claimed
            entries.append({**entry, "fingerprint": claimed})
    return entries


class Log:
    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        entries = check(path)
        self.number = len(entries)
        self.last = entries[-1]["fingerprint"] if entries else START
        self._file = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)

    def add(self, event, who, **details):
        """Write one line and wait until it is on the disk. If this fails, the caller must stop."""
        with self._lock:
            entry = {"number": self.number + 1, "at": now(), "event": event, "who": who,
                     "details": details, "previous": self.last}
            mark = fingerprint(canonical(entry))
            os.write(self._file, (canonical({**entry, "fingerprint": mark}) + "\n").encode())
            os.fsync(self._file)
            self.number, self.last = entry["number"], mark
            return entry["number"]
