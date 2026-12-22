"""People who approve, and tokens for agents. Two separate files, two separate kinds of login."""

import hashlib
import hmac
import json
import os
import secrets
import time

COST = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}


def _load(path):
    try:
        with open(path, encoding="utf-8") as file:
            return json.load(file)
    except FileNotFoundError:
        return {}


def _save(path, data):
    temporary = f"{path}.new"
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
        json.dump(data, file, indent=1)
    os.replace(temporary, path)


def _hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **COST).hex()


class People:
    """Passwords are stored as scrypt hashes. Five wrong tries lock a name for five minutes."""

    def __init__(self, path):
        self.path, self._wrong = path, {}

    def names(self):
        return list(_load(self.path))

    def add(self, name, password):
        if len(password) < 10:
            raise ValueError("The password needs at least 10 characters")
        people, salt = _load(self.path), secrets.token_hex(16)
        people[name] = {"salt": salt, "hash": _hash(password, salt)}
        _save(self.path, people)

    def locked(self, name):
        tries = [t for t in self._wrong.get(name, []) if t > time.time() - 300]
        self._wrong[name] = tries
        return len(tries) >= 5

    def check(self, name, password):
        if self.locked(name):
            return False
        people = _load(self.path)
        person = people.get(name) or {"salt": "00" * 16, "hash": ""}
        good = hmac.compare_digest(_hash(password[:200], person["salt"]), person["hash"])
        if good:
            self._wrong.pop(name, None)
        elif name in people:
            self._wrong.setdefault(name, []).append(time.time())
        return good


class Agents:
    def __init__(self, path):
        self.path = path

    def add(self, name):
        token = "abw_" + secrets.token_urlsafe(32)
        agents = _load(self.path)
        agents[name] = hashlib.sha256(token.encode()).hexdigest()
        _save(self.path, agents)
        return token

    def name(self, token):
        digest = hashlib.sha256(token.encode()).hexdigest()
        return next((n for n, known in _load(self.path).items() if hmac.compare_digest(known, digest)), None)
