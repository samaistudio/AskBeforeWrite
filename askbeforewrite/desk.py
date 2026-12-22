"""The desk: applies the rules, keeps proposals, and runs what a person approved."""

import json
import math
import re
import secrets
import sqlite3
import threading
import time
from collections import deque
from datetime import date, datetime

from . import text
from .errors import OdooRefused, OdooUnclear, Refused
from .log import canonical, fingerprint

READABLE = {"char", "text", "html", "integer", "float", "monetary", "boolean", "date", "datetime", "selection", "many2one"}
CHANGEABLE = READABLE - {"html"}
NUMBERS = {"integer", "float", "monetary"}
TEXTS = {"char", "text", "html"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
  id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT NOT NULL, kind TEXT NOT NULL, action TEXT NOT NULL,
  record_id INTEGER, state TEXT NOT NULL, created REAL NOT NULL, ends REAL NOT NULL, same TEXT NOT NULL,
  content TEXT, salt TEXT, mark TEXT NOT NULL, decided_by TEXT, decided REAL, note TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS seen (
  agent TEXT, kind TEXT, record_id INTEGER, label TEXT, field TEXT, words TEXT, at REAL,
  PRIMARY KEY (agent, kind, record_id, field));
CREATE TABLE IF NOT EXISTS reads (agent TEXT, at REAL, records INTEGER);
"""


class NotPossible(Exception):
    """A person pressed a button that no longer applies. The message is for that person."""


class Desk:
    def __init__(self, policy, reader, writer, log, database):
        self.policy, self.reader, self.writer, self.log = policy, reader, writer, log
        self.lock = threading.RLock()
        self.db = sqlite3.connect(database, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.executescript(SCHEMA)
        self._info, self._calls = {}, {}
        for row in self._rows("SELECT id FROM proposals WHERE state='running'"):
            self._finish(row["id"], "unclear", "The desk stopped while this was running. Please look at the record in Odoo.")

    def _rows(self, sql, *values):
        """All reading goes through here: one connection, one thread at a time, and the complete answer."""
        with self.lock:
            return self.db.execute(sql, values).fetchall()

    # What Odoo says about fields

    def info(self, kind):
        if kind.model not in self._info:
            self._info[kind.model] = self.reader.call(
                kind.model, "fields_get",
                attributes=["type", "string", "store", "readonly", "relation", "selection", "currency_field", "searchable"])
        return self._info[kind.model]

    def label(self, kind, name):
        """The name of a field as people see it in Odoo."""
        return self.info(kind).get(name, {}).get("string") or name

    def rule_problems(self):
        """Compare the rules with the real fields in Odoo."""
        problems = []
        for kind in self.policy.kinds.values():
            try:
                info = self.info(kind)
            except OdooRefused as error:
                problems.append(f"{kind.name}: {kind.model} cannot be read: {error}")
                continue
            conditions = [*kind.only_where, *kind.change_only_where]
            for name in dict.fromkeys([*kind.may_read, *kind.may_create, *conditions, *kind.always]):
                if name not in info:
                    problems.append(f"{kind.name}: Odoo has no field {name}, or the reading login may not see it")
                elif info[name]["type"] not in READABLE:
                    problems.append(f"{kind.name}: {name} has the type {info[name]['type']}, which is not supported")
            for name, rule in [*kind.may_change.items(), *kind.may_create.items()]:
                field = info.get(name)
                if not field:
                    continue
                if field["type"] not in CHANGEABLE:
                    problems.append(f"{kind.name}: {name} has the type {field['type']} and cannot be proposed")
                if field.get("readonly"):
                    problems.append(f"{kind.name}: {name} is read only in Odoo")
                if field["type"] not in NUMBERS and {"at_least", "at_most", "change_at_most_percent"} & set(rule):
                    problems.append(f"{kind.name}: {name} is not a number, so it cannot have a limit in numbers")
            for name in kind.only_where:
                field = info.get(name)
                if field and not field.get("store"):
                    problems.append(f"{kind.name}: only_where cannot use {name}, because Odoo does not store it")
                if field and field["type"] == "monetary":
                    problems.append(f"{kind.name}: only_where cannot use the amount {name}. Use change_only_where")
            for name in kind.may_create:
                if name in kind.always:
                    problems.append(f"{kind.name}: {name} is in may_create and in always_set")
        return problems

    # Small helpers

    def kind(self, name):
        kind = self.policy.kinds.get(name)
        if not kind:
            raise Refused(f"This kind of record is not open to the agent. Open are: {', '.join(self.policy.kinds)}")
        return kind

    def count_call(self, agent):
        """At most so many calls per minute. Only the first refusal per minute goes into the log."""
        with self.lock:
            calls, limit, moment = self._calls.setdefault(agent, deque()), self.policy.limits["calls_per_minute"], time.time()
            while calls and calls[0] < moment - 60:
                calls.popleft()
            calls.append(moment)
            if len(calls) > limit:
                if len(calls) == limit + 1:
                    self.log.add("refused", f"agent {agent}", reason="too many calls in one minute")
                if len(calls) > limit * 2:
                    calls.popleft()
                raise Refused("Too many calls. Wait a minute.")

    def refused(self, agent, reason, **details):
        self.log.add("refused", f"agent {agent}", reason=reason, **details)

    @staticmethod
    def _holds(rule, value):
        if isinstance(value, (list, tuple)):
            value = value[0]
        number = isinstance(value, (int, float)) and not isinstance(value, bool)
        return (("is" not in rule or value == rule["is"]) and ("one_of" not in rule or value in rule["one_of"])
                and ("at_least" not in rule or (number and value >= rule["at_least"]))
                and ("at_most" not in rule or (number and value <= rule["at_most"])))

    @staticmethod
    def _domain(conditions):
        words = {"is": "=", "one_of": "in", "at_least": ">=", "at_most": "<="}
        return [[name, words[w], v] for name, rule in conditions.items() for w, v in rule.items()]

    def _currency_ok(self, field, record):
        """An amount is only compared with a limit if it is in the currency of the rules."""
        source = field.get("currency_field")
        if field["type"] != "monetary" or not source:
            return True
        currency = record.get(source)
        return bool(currency) and currency[1] == self.policy.currency

    def _for_agent(self, value, field):
        if field["type"] == "many2one":
            return {"id": value[0], "name": text.clean(value[1], limit=200)} if value else None
        if field["type"] in ("text", "html"):
            return {"text_from_record": text.clean(value, field["type"] == "html")} if value else None
        if field["type"] in ("char", "selection"):
            return text.clean(value, limit=500) if value else None
        return None if value is False and field["type"] != "boolean" else value

    def _for_person(self, value, field):
        if field["type"] == "boolean":
            return "yes" if value else "no"
        if value is False or value is None or value == "":
            return "empty"
        if field["type"] == "many2one":
            return text.clean(value[1] if isinstance(value, (list, tuple)) else value, limit=200)
        if field["type"] == "selection":
            return dict(map(tuple, field.get("selection") or [])).get(value, value)
        if field["type"] == "monetary" or field["type"] == "float":
            return f"{value:,.2f}"
        return text.clean(value, field["type"] == "html", 1500)

    # Reading

    def search(self, agent, kind_name, filters=None, fields=None, order=None, limit=None, skip=0):
        kind = self.kind(kind_name)
        info = self.info(kind)
        fields = fields or kind.may_read
        if not isinstance(fields, list) or not all(isinstance(f, str) for f in fields):
            raise Refused("fields must be a list of names")
        closed = [f for f in fields if f not in kind.may_read]
        if closed:
            raise Refused(f"Not open to the agent: {', '.join(closed)[:200]}. Open are: {', '.join(kind.may_read)}")
        domain = self._domain(kind.only_where) + self._filters(kind, info, filters or [])
        order_text = "id"
        if order:
            match = re.fullmatch(r"([a-z][a-z0-9_]*)( asc| desc)?", str(order))
            if not match or match[1] not in [*kind.may_read, "id"] or (match[1] != "id" and (
                    not info[match[1]].get("store") or info[match[1]]["type"] == "many2one")):
                raise Refused("order must be one open field, for example 'name' or 'name desc'")
            order_text = order if match[1] == "id" else f"{order}, id"
        largest = self.policy.limits["records_per_read"]
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 1):
            raise Refused("limit must be a whole number of at least 1")
        if isinstance(skip, bool) or not isinstance(skip, int) or skip < 0:
            raise Refused("skip must be a whole number")
        with self.lock:
            left = self.policy.limits["records_per_day"] - self._rows(
                "SELECT coalesce(sum(records),0) FROM reads WHERE agent=? AND at>?", agent, time.time() - 86400)[0][0]
            if left <= 0:
                raise Refused("The number of records for today is used up")
            wanted = min(limit or largest, largest, left)
            rows = self.reader.call(kind.model, "search_read", domain, fields=[*dict.fromkeys([*fields, "display_name"])],
                                    limit=wanted, offset=skip, order=order_text)
            self.log.add("read", f"agent {agent}", kind=kind.name, records=[r["id"] for r in rows], fields=fields,
                         filtered_by=[f["field"] for f in filters or []])
            self.db.execute("INSERT INTO reads VALUES (?,?,?)", (agent, time.time(), len(rows)))
            self._remember(agent, kind, info, fields, rows)
        return {"kind": kind.name, "records": [{"id": r["id"], **{f: self._for_agent(r[f], info[f]) for f in fields}} for r in rows],
                "more_may_exist": len(rows) == wanted}

    def _filters(self, kind, info, filters):
        """Only open fields, and no way to test the contents of closed ones.

        In Odoo, searching a linked record by name also searches its e-mail and tax number.
        So a linked record can only be filtered by its id, and names that Odoo computes not at all.
        """
        if not isinstance(filters, list) or len(filters) > 10:
            raise Refused("filters must be a list with at most 10 entries")
        domain = []
        for item in filters:
            if not isinstance(item, dict) or set(item) != {"field", "how", "value"}:
                raise Refused("Each filter needs field, how and value")
            name, how, value = item["field"], item["how"], item["value"]
            if name == "id":
                kind_of, stored = "integer", True
            elif name in kind.may_read:
                kind_of, stored = info[name]["type"], info[name].get("store")
            else:
                raise Refused(f"Not open to the agent as a filter. Open are: id, {', '.join(kind.may_read)}")
            if not stored:
                raise Refused(f"{name} cannot be used as a filter")
            if how not in ("is", "contains", "at_least", "at_most"):
                raise Refused("how must be is, contains, at_least or at_most")
            if value is not None and (not isinstance(value, (str, int, float)) or len(str(value)) > 200):
                raise Refused("The value of a filter must be a short text or a number")
            if how == "contains" and (kind_of not in TEXTS or not isinstance(value, str) or not value):
                raise Refused("contains works for texts only")
            if how in ("at_least", "at_most") and (kind_of not in NUMBERS | {"date", "datetime"} or value is None or isinstance(value, bool)):
                raise Refused(f"{how} works for numbers and dates only")
            if kind_of == "many2one" and (how != "is" or isinstance(value, (str, bool))):
                raise Refused(f"{name} can only be filtered with is and the id of the record")
            if kind_of in NUMBERS and isinstance(value, str):
                raise Refused(f"{name} needs a number")
            domain.append([name, {"is": "=", "contains": "ilike", "at_least": ">=", "at_most": "<="}[how],
                           False if value is None else value])
        return domain

    def _remember(self, agent, kind, info, fields, rows):
        """Keep the texts the agent has just seen for a short time, to find the source of a value later."""
        self.db.execute("DELETE FROM seen WHERE at<?", (time.time() - self.policy.limits["remember_reads_hours"] * 3600,))
        for row in rows:
            for name in fields:
                if info[name]["type"] in TEXTS and row[name]:
                    self.db.execute("INSERT OR REPLACE INTO seen VALUES (?,?,?,?,?,?,?)", (
                        agent, kind.name, row["id"], text.clean(row["display_name"], limit=120), name,
                        text.clean(row[name], info[name]["type"] == "html"), time.time()))

    def _source(self, agent, value, field):
        """Where did the agent get this value? Looks in the texts it read in Odoo."""
        if field["type"] not in TEXTS | NUMBERS | {"date"} or value is False:
            return {"found": None, "places": []}
        places, unknown = [], False
        for row in self._rows("SELECT * FROM seen WHERE agent=? AND at>? ORDER BY at DESC",
                              agent, time.time() - self.policy.limits["remember_reads_hours"] * 3600):
            hit = text.appears_in(value, field["type"], row["words"])
            unknown = unknown or hit is None
            if hit and len(places) < 3:
                info = self.info(self.policy.kinds[row["kind"]]) if row["kind"] in self.policy.kinds else {}
                places.append({"kind": row["kind"], "label": row["label"], "record_id": row["record_id"], "at": row["at"],
                               "field": info.get(row["field"], {}).get("string", row["field"]), "text": row["words"][:700]})
        return {"found": True if places else None if unknown else False, "places": places}

    # Proposing

    def _typed(self, name, value, field, rule, before=None):
        """Check one new value against its type and its limits. Returns what will be sent to Odoo."""
        kind_of = field["type"]
        if value is None or value == "":
            if {"at_least", "at_most", "one_of", "change_at_most_percent"} & set(rule) or kind_of in NUMBERS | {"boolean"}:
                raise Refused(f"{name} cannot be emptied")
            return False
        if kind_of == "boolean":
            if not isinstance(value, bool):
                raise Refused(f"{name} must be true or false")
        elif kind_of in NUMBERS:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or abs(value) > 1e12:
                raise Refused(f"{name} must be a plain number")
            if kind_of == "integer" and int(value) != value:
                raise Refused(f"{name} must be a whole number")
            value = int(value) if kind_of == "integer" else float(value)
            if "at_least" in rule and value < rule["at_least"]:
                raise Refused(f"{name} may not be below {rule['at_least']}")
            if "at_most" in rule and value > rule["at_most"]:
                raise Refused(f"{name} may not be above {rule['at_most']}")
            if "change_at_most_percent" in rule and before is not None:
                if not before:
                    raise Refused(f"{name} is 0 now, so a limit in percent cannot be checked. A person must change it in Odoo")
                if abs(value - before) > abs(before) * rule["change_at_most_percent"] / 100 + 1e-9:
                    raise Refused(f"{name} may change by at most {rule['change_at_most_percent']} percent")
        elif kind_of == "date":
            try:
                date.fromisoformat(value if len(value) == 10 else "")
            except (TypeError, ValueError):
                raise Refused(f"{name} must be a date like 2027-01-31") from None
        elif kind_of == "datetime":
            try:
                datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
            except (TypeError, ValueError):
                raise Refused(f"{name} must be a time in UTC like 2027-01-31 14:00:00") from None
        elif kind_of == "selection":
            if value not in [option[0] for option in field.get("selection") or []]:
                raise Refused(f"{name} must be one of the values Odoo offers")
        elif kind_of == "many2one":
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise Refused(f"{name} must be the id of a record")
        else:
            if not isinstance(value, str):
                raise Refused(f"{name} must be a text")
            if len(value) > min(rule.get("longest", 1000), 10000):
                raise Refused(f"{name} may have at most {min(rule.get('longest', 1000), 10000)} characters")
            if any(text.invisible(c) for c in value) or (kind_of == "char" and re.search(r"[\n\t]", value)):
                raise Refused(f"{name} contains hidden characters")
            value = value.strip()
            if not value:
                raise Refused(f"{name} contains only spaces")
        if "one_of" in rule and value not in rule["one_of"]:
            raise Refused(f"{name} must be one of: {', '.join(map(str, rule['one_of']))}")
        return value

    def _record(self, kind, record_id):
        info = self.info(kind)
        names = dict.fromkeys([*kind.may_read, *kind.change_only_where])
        extra = [info[n]["currency_field"] for n in names if info[n]["type"] == "monetary" and info[n].get("currency_field")]
        rows = self.reader.call(kind.model, "search_read", self._domain(kind.only_where) + [["id", "=", record_id]],
                                fields=[*names, *extra, "display_name", "write_date"], limit=1)
        return rows[0] if rows else None

    def _change_allowed(self, kind, record, changes):
        """All rules for one change. Called when it is proposed and again when it is approved."""
        info = self.info(kind)
        closed = [n for n in changes if n not in kind.may_change]
        if closed:
            allowed = ", ".join(kind.may_change) or "nothing"
            raise Refused(f"May not be changed for {kind.name}: {', '.join(closed)[:200]}. Allowed: {allowed}")
        for name, rule in kind.change_only_where.items():
            if not self._currency_ok(info[name], record):
                raise Refused(f"{name} is not in {self.policy.currency}, so the limit cannot be checked")
            if not self._holds(rule, record[name]):
                raise Refused(f"This {kind.name} may not be changed, because the rules ask for certain values of {name}")
        result = {}
        for name, value in changes.items():
            rule = kind.may_change[name]
            if {"at_least", "at_most", "change_at_most_percent"} & set(rule) and not self._currency_ok(info[name], record):
                raise Refused(f"{name} is not in {self.policy.currency}, so the limit cannot be checked")
            result[name] = self._typed(name, value, info[name], rule, record[name] or 0)
        return result

    def _link_name(self, field, value):
        if field["type"] != "many2one" or not value:
            return value
        rows = self.reader.call(field["relation"], "search_read", [["id", "=", value]], fields=["display_name"], limit=1)
        if not rows:
            raise Refused("The linked record does not exist or is not open")
        return rows[0]["display_name"]

    def propose_change(self, agent, kind_name, record_id, changes, reason):
        kind = self.kind(kind_name)
        self._check_input(changes, reason)
        if isinstance(record_id, bool) or not isinstance(record_id, int) or record_id < 1:
            raise Refused("record_id must be the id of a record")
        if not kind.may_change:
            raise Refused(f"Nothing may be changed for {kind.name}")
        record = self._record(kind, record_id)
        if not record:
            raise Refused(f"There is no open {kind.name} with this id")
        info = self.info(kind)
        new = self._change_allowed(kind, record, changes)
        old = {n: record[n][0] if info[n]["type"] == "many2one" and record[n] else record[n] for n in new}
        new = {n: v for n, v in new.items() if v != old[n]}
        if not new:
            raise Refused("The record already has these values")
        rows = [self._row(agent, n, v, info[n], kind.may_change[n], record[n]) for n, v in new.items()]
        around = [{"label": info[n]["string"], "value": self._for_person(record[n], info[n]), "long": info[n]["type"] in ("text", "html")}
                  for n in kind.may_read if n not in new]
        return self._store(agent, kind, "change", record_id, new, {
            "title": self._title(kind, info, record), "values": new, "rows": rows, "around": around,
            "record": record, "reason": text.clean(reason, limit=600)})

    def _title(self, kind, info, record):
        name = kind.title_from
        return self._for_person(record[name], info[name])[:160] if name and record[name] else text.clean(record["display_name"], limit=160)

    def propose_new(self, agent, kind_name, values, reason):
        kind = self.kind(kind_name)
        self._check_input(values, reason)
        new = self._new_allowed(kind, values)
        info = self.info(kind)
        rows = [self._row(agent, n, v, info[n], kind.may_create[n], None) for n, v in new.items()]
        around = [{"label": info[n]["string"], "value": self._for_person(v, info[n]) + " (always set by the rules)", "long": False}
                  for n, v in kind.always.items()]
        title = next((str(v) for n, v in new.items() if n == "name"), f"New {kind.name}")
        return self._store(agent, kind, "create", None, new, {
            "title": title, "values": new, "rows": rows, "around": around, "record": None, "reason": text.clean(reason, limit=600)})

    def _new_allowed(self, kind, values):
        if not kind.may_create:
            raise Refused(f"A new {kind.name} may not be proposed")
        closed = [n for n in values if n not in kind.may_create]
        if closed:
            raise Refused(f"Not allowed in a new {kind.name}: {', '.join(closed)[:200]}. Allowed: {', '.join(kind.may_create)}")
        info = self.info(kind)
        return {n: self._typed(n, v, info[n], kind.may_create[n]) for n, v in values.items()}

    def _check_input(self, values, reason):
        if not isinstance(values, dict) or not values or len(values) > 20:
            raise Refused("Give between 1 and 20 fields with their new values")
        if not isinstance(reason, str) or not reason.strip():
            raise Refused("A short reason is needed, a person will read it")

    def _row(self, agent, name, value, field, rule, before):
        shown = self._link_name(field, value) if field["type"] == "many2one" else value
        warnings = []
        if isinstance(value, str) and text.mixed_alphabets(value):
            warnings.append("The new value mixes letters from different alphabets. This is a common trick to imitate a name or address.")
        return {"field": name, "label": field["string"], "before": None if before is None else self._for_person(before, field),
                "after": self._for_person(shown, field), "source": self._source(agent, value, field),
                "warnings": warnings, "password_again": bool(rule.get("password_again"))}

    def _store(self, agent, kind, action, record_id, values, content):
        limits, moment = self.policy.limits, time.time()
        content = json.loads(json.dumps(content))
        salt = secrets.token_hex(16)
        mark = fingerprint(salt + canonical(content))
        same = fingerprint(canonical([agent, kind.name, action, record_id, values]))
        with self.lock:
            self.expire()
            twin = self._rows("SELECT id FROM proposals WHERE same=? AND state IN ('waiting','running')", same)
            if twin:
                return {"proposal": twin[0]["id"], "state": "waiting", "note": "The same proposal is already waiting."}
            waiting = self._rows("SELECT count(*) FROM proposals WHERE agent=? AND state IN ('waiting','running')", agent)[0][0]
            if waiting >= limits["waiting_at_once"]:
                raise Refused(f"{waiting} proposals are already waiting for a person. Wait until some are decided")
            today = self._rows("SELECT count(*) FROM proposals WHERE agent=? AND created>?", agent, moment - 86400)[0][0]
            if today >= limits["proposals_per_day"]:
                raise Refused("The number of proposals for today is used up")
            self.db.execute("BEGIN IMMEDIATE")
            try:
                number = self.db.execute(
                    "INSERT INTO proposals (agent,kind,action,record_id,state,created,ends,same,content,salt,mark) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (agent, kind.name, action, record_id, "waiting", moment, moment + limits["proposal_valid_hours"] * 3600,
                     same, canonical(content), salt, mark)).lastrowid
                self.log.add("proposed", f"agent {agent}", proposal=number, kind=kind.name, action=action, record=record_id,
                             fields=sorted(values), content=mark)
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return {"proposal": number, "state": "waiting",
                "note": "Nothing has changed in Odoo. A person decides on the approval page. You cannot approve it yourself."}

    def status(self, agent, number):
        self.expire()
        rows = self._rows("SELECT * FROM proposals WHERE id=? AND agent=?", number, agent) if isinstance(number, int) else []
        if not rows:
            raise Refused("There is no such proposal from this agent")
        row = rows[0]
        return {"proposal": row["id"], "state": row["state"], "message": row["note"] or "", "result": row["result"] or ""}

    # Deciding

    def expire(self):
        with self.lock:
            for row in self._rows("SELECT id FROM proposals WHERE state='waiting' AND ends<?", time.time()):
                self._finish(row["id"], "expired", "Nobody decided in time.")

    def _finish(self, number, state, result, **details):
        with self.lock:
            self.db.execute("UPDATE proposals SET state=?, result=? WHERE id=?", (state, result, number))
            self.log.add(state, "desk", proposal=number, **details)

    def proposal(self, number):
        rows = self._rows("SELECT * FROM proposals WHERE id=?", number)
        if not rows:
            return None
        row, found = rows[0], dict(rows[0])
        found["content"] = json.loads(row["content"]) if row["content"] else None
        return found

    def proposals(self, open_ones, limit=100):
        self.expire()
        marks = "state IN ('waiting','running')" if open_ones else "state NOT IN ('waiting','running')"
        order = "created" if open_ones else "coalesce(decided, created) DESC"
        rows = self._rows(f"SELECT id FROM proposals WHERE {marks} ORDER BY {order} LIMIT ?", limit)
        return [self.proposal(row["id"]) for row in rows]

    def needs_password(self, proposal):
        kind = self.policy.kinds.get(proposal["kind"])
        rules = (kind.may_change if proposal["action"] == "change" else kind.may_create) if kind else {}
        return any(row["password_again"] or rules.get(row["field"], {}).get("password_again") for row in proposal["content"]["rows"])

    def reject(self, person, number, mark, note=""):
        with self.lock:
            self._still_waiting(number, mark)
            note = text.clean(note, limit=300)
            self.db.execute("UPDATE proposals SET state='rejected', decided_by=?, decided=?, note=? WHERE id=?",
                            (person, time.time(), note, number))
            self.log.add("rejected", person, proposal=number)

    def _still_waiting(self, number, mark):
        self.expire()
        found = self.proposal(number)
        if not found:
            raise NotPossible("There is no such proposal.")
        if found["state"] != "waiting":
            raise NotPossible(f"This proposal was already decided. It is now: {found['state']}.")
        if found["mark"] != mark or fingerprint(found["salt"] + canonical(found["content"])) != mark:
            raise NotPossible("This proposal is not the one that was shown. Please open it again.")
        return found

    def approve(self, person, number, mark):
        """Run one proposal, once, exactly as shown, and only if the record is still the same."""
        with self.lock:
            found = self._still_waiting(number, mark)
            kind = self.policy.kinds.get(found["kind"])
            content, values = found["content"], found["content"]["values"]
            try:
                if not kind:
                    raise Refused("This kind of record is no longer open")
                if found["action"] == "change":
                    record = self._record(kind, found["record_id"])
                    if record != content["record"]:
                        self.db.execute("UPDATE proposals SET decided_by=?, decided=? WHERE id=?", (person, time.time(), number))
                        self._finish(number, "outdated", "The record changed after this was proposed, so nothing was done.", tried_by=person)
                        return "outdated"
                    checked = self._change_allowed(kind, record, values)
                else:
                    checked = self._new_allowed(kind, values)
                if checked != values:
                    raise Refused("The values no longer pass the rules")
            except Refused as error:
                self.db.execute("UPDATE proposals SET decided_by=?, decided=? WHERE id=?", (person, time.time(), number))
                self._finish(number, "outdated", f"The rules no longer allow this: {error}.", tried_by=person)
                return "outdated"
            except (OdooRefused, OdooUnclear) as error:
                raise NotPossible(f"Odoo could not be asked, nothing was done. {error}.") from None

            self.db.execute("BEGIN IMMEDIATE")
            try:
                self.db.execute("UPDATE proposals SET state='running', decided_by=?, decided=? WHERE id=?", (person, time.time(), number))
                self.log.add("approved", person, proposal=number, content=mark)
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            return self._run(found, kind, values)

    def _run(self, found, kind, values):
        number, record_id = found["id"], found["record_id"]
        try:
            if found["action"] == "change":
                self.writer.call(kind.model, "write", [record_id], values)
            else:
                record_id = self.writer.call(kind.model, "create", {**values, **kind.always})
                self.db.execute("UPDATE proposals SET record_id=? WHERE id=?", (record_id, number))
        except OdooRefused as error:
            self._finish(number, "failed", f"Odoo refused the change, nothing was saved: {error}")
            return "failed"
        except OdooUnclear:
            self._finish(number, "unclear", "Odoo did not answer. Please look at the record in Odoo before you try again.")
            return "unclear"
        try:
            after = self._record(kind, record_id)
        except (OdooRefused, OdooUnclear):
            after = None
        info, different = self.info(kind), []
        for name, value in values.items():
            stored = after and (after[name][0] if info[name]["type"] == "many2one" and after[name] else after[name])
            same = after and (stored == value or (info[name]["type"] in ("float", "monetary") and abs(stored - value) < 0.005))
            if not same:
                different.append(info[name]["string"])
        if different:
            result = "Sent to Odoo, but Odoo now shows something else for: " + ", ".join(different) + ". Please look at the record."
        else:
            result = "Saved in Odoo, and read back to be sure."
        self._finish(number, "done", result, record=record_id, read_back=not different)
        return "done"

    def erase(self, days):
        """Remove the contents of old, finished proposals. The log and its fingerprints stay."""
        with self.lock:
            numbers = [r["id"] for r in self._rows(
                "SELECT id FROM proposals WHERE content IS NOT NULL AND state NOT IN ('waiting','running') AND coalesce(decided,created)<?",
                time.time() - days * 86400)]
            for number in numbers:
                self.db.execute("UPDATE proposals SET content=NULL, salt=NULL, note=NULL, result=NULL WHERE id=?", (number,))
            if numbers:
                self.log.add("erased", "desk", proposals=numbers)
            return len(numbers)
