"""Reads the rules file and refuses anything that is unclear."""

import hashlib
import re
from dataclasses import dataclass, field

import yaml

NEVER_MODELS = re.compile(r"^(ir\.|base\.|res\.users|res\.groups|auth|mail\.|payment\.|res\.config|iap\.|fetchmail\.|discuss\.|bus\.)")
NEVER_FIELDS = re.compile(r"(password|secret|token|api_?key|totp|signup|access_url)", re.I)
LIMITS = {"records_per_read": 20, "records_per_day": 1000, "calls_per_minute": 60, "waiting_at_once": 10,
          "proposals_per_day": 30, "proposal_valid_hours": 24, "remember_reads_hours": 24}
CONDITIONS = {"is", "one_of", "at_least", "at_most"}
CHANGE_RULES = {"at_least", "at_most", "change_at_most_percent", "one_of", "longest", "password_again"}


class BadPolicy(Exception):
    pass


class _Strict(yaml.SafeLoader):
    """YAML silently keeps the last of two equal keys. In a rules file that must be an error."""


def _no_duplicates(loader, node, deep=False):
    keys = [loader.construct_object(key, deep=True) for key, _ in node.value]
    for key in keys:
        if keys.count(key) > 1:
            raise BadPolicy(f'"{key}" is written twice (line {node.start_mark.line + 1})')
    return yaml.SafeLoader.construct_mapping(loader, node, deep)


_Strict.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_duplicates)


@dataclass
class Kind:
    name: str
    model: str
    may_read: list
    may_change: dict = field(default_factory=dict)
    may_create: dict = field(default_factory=dict)
    always: dict = field(default_factory=dict)
    only_where: dict = field(default_factory=dict)
    change_only_where: dict = field(default_factory=dict)
    title_from: str = ""


@dataclass
class Policy:
    company: str
    currency: str
    limits: dict
    kinds: dict
    mark: str


def _known(data, allowed, where):
    if not isinstance(data, dict):
        raise BadPolicy(f"{where} must be a list of names with values")
    for key in data:
        if key not in allowed:
            raise BadPolicy(f'{where}: "{key}" is not a known word. Known: {", ".join(sorted(allowed))}')


def _number(value, where):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or abs(value) == float("inf"):
        raise BadPolicy(f"{where} must be a number")
    return value


def _conditions(data, where, reading):
    data = data or {}
    if not isinstance(data, dict):
        raise BadPolicy(f"{where} must name fields and conditions")
    for name, rule in data.items():
        _known(rule, CONDITIONS, f"{where}, {name}")
        if not rule:
            raise BadPolicy(f"{where}, {name}: the condition is empty")
        for word in ("at_least", "at_most"):
            if word in rule:
                _number(rule[word], f"{where}, {name}, {word}")
        if "one_of" in rule and not (isinstance(rule["one_of"], list) and rule["one_of"]):
            raise BadPolicy(f"{where}, {name}, one_of must be a list")
        if not reading and name.startswith("_"):
            raise BadPolicy(f"{where}: {name} is not a field")
    return data


def _changes(data, where):
    data = data or {}
    if not isinstance(data, dict):
        raise BadPolicy(f'{where} must name fields, for example "phone: yes"')
    result = {}
    for name, rule in data.items():
        rule = {} if rule is True else rule
        if rule is False or rule is None:
            raise BadPolicy(f'{where}, {name}: write "yes", or a limit. To forbid a field, leave it out')
        _known(rule, CHANGE_RULES, f"{where}, {name}")
        for word in ("at_least", "at_most", "change_at_most_percent", "longest"):
            if word in rule:
                _number(rule[word], f"{where}, {name}, {word}")
        if "password_again" in rule and not isinstance(rule["password_again"], bool):
            raise BadPolicy(f"{where}, {name}, password_again must be yes or no")
        if "one_of" in rule and not (isinstance(rule["one_of"], list) and rule["one_of"]):
            raise BadPolicy(f"{where}, {name}, one_of must be a list")
        result[name] = rule
    return result


def load(path):
    with open(path, "rb") as file:
        raw = file.read()
    try:
        data = yaml.load(raw, _Strict)
    except yaml.YAMLError as error:
        raise BadPolicy(f"The rules file cannot be read: {error}") from None
    _known(data, {"company", "currency", "limits", "records"}, "The rules file")
    for word in ("company", "currency", "records"):
        if not data.get(word):
            raise BadPolicy(f'The rules file needs "{word}"')
    limits = data.get("limits") or {}
    _known(limits, set(LIMITS), "limits")
    for name, value in limits.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise BadPolicy(f"limits, {name} must be a whole number of at least 1")
    if not isinstance(data["records"], dict):
        raise BadPolicy('"records" must name the kinds of records')
    kinds = {}
    for name, part in data["records"].items():
        where = f'"{name}"'
        _known(part, {"odoo_model", "may_read", "only_where", "may_change", "change_only_where", "may_create", "always_set", "title_from"}, where)
        model = part.get("odoo_model")
        if not isinstance(model, str) or not model:
            raise BadPolicy(f"{where} needs an odoo_model")
        if NEVER_MODELS.match(model):
            raise BadPolicy(f"{where}: {model} holds logins, rights, messages or settings and is never open to an agent")
        reads = part.get("may_read")
        if not (isinstance(reads, list) and reads and all(isinstance(f, str) for f in reads)):
            raise BadPolicy(f"{where} needs a list may_read")
        kind = Kind(name=str(name), model=model, may_read=reads,
                    may_change=_changes(part.get("may_change"), f"{where}, may_change"),
                    may_create=_changes(part.get("may_create"), f"{where}, may_create"),
                    always=part.get("always_set") or {},
                    only_where=_conditions(part.get("only_where"), f"{where}, only_where", True),
                    change_only_where=_conditions(part.get("change_only_where"), f"{where}, change_only_where", False))
        for fieldname in [*reads, *kind.may_change, *kind.may_create, *kind.only_where, *kind.change_only_where, *kind.always]:
            if not re.fullmatch(r"[a-z][a-z0-9_]*", str(fieldname)):
                raise BadPolicy(f'{where}: "{fieldname}" is not a plain field name')
            if NEVER_FIELDS.search(fieldname):
                raise BadPolicy(f"{where}: the field {fieldname} looks like a password or key and is never open to an agent")
        hidden = [f for f in [*kind.may_change, *kind.may_create] if f not in reads]
        if hidden:
            raise BadPolicy(f"{where}: {', '.join(hidden)} may be changed but not read. Add it to may_read")
        kind.title_from = part.get("title_from") or ""
        if kind.title_from and kind.title_from not in reads:
            raise BadPolicy(f"{where}: title_from must be a field from may_read")
        kinds[kind.name] = kind
    return Policy(company=str(data["company"]), currency=str(data["currency"]), limits={**LIMITS, **limits},
                  kinds=kinds, mark=hashlib.sha256(raw).hexdigest())


def condition_text(name, rule):
    words = {"is": "is {}", "at_least": "is at least {}", "at_most": "is at most {}"}
    parts = [words[w].format(v) if w != "one_of" else "is one of " + ", ".join(map(str, v)) for w, v in rule.items()]
    return f"{name} {' and '.join(parts)}"


def rule_text(rule):
    parts = []
    if "at_least" in rule:
        parts.append(f"not below {rule['at_least']}")
    if "at_most" in rule:
        parts.append(f"not above {rule['at_most']}")
    if "change_at_most_percent" in rule:
        parts.append(f"at most {rule['change_at_most_percent']} percent up or down")
    if "one_of" in rule:
        parts.append("only " + ", ".join(map(str, rule["one_of"])))
    if "longest" in rule:
        parts.append(f"at most {rule['longest']} characters")
    if rule.get("password_again"):
        parts.append("the person must type the password again")
    return ", ".join(parts) or "any value, after approval"


def explain(policy, label=lambda kind, name: name):
    """The rules in plain sentences, as (heading, sentences). With label, fields get the names people see in Odoo."""
    limits = policy.limits
    result = [("Everywhere", [
        "The agent can read and propose. It cannot change, delete, post or confirm anything itself.",
        f"It gets at most {limits['records_per_read']} records per question and {limits['records_per_day']} per day.",
        f"It may make {limits['proposals_per_day']} proposals per day, and {limits['waiting_at_once']} may wait at the same time.",
        f"A proposal nobody decides about ends after {limits['proposal_valid_hours']} hours.",
        f"Amounts in the rules are in {policy.currency}. If Odoo stores another currency with a limited amount, the change is refused.",
        "Whatever is not listed here is closed."])]
    for kind in policy.kinds.values():
        def call(name, kind=kind):
            return label(kind, name)
        lines = ["It may read: " + ", ".join(map(call, kind.may_read)) + "."]
        if kind.only_where:
            lines.append("Only records where " + " and ".join(condition_text(call(n), r) for n, r in kind.only_where.items()) + ".")
        for name, rule in kind.may_change.items():
            lines.append(f"It may propose a new value for {call(name)}: {rule_text(rule)}.")
        if kind.change_only_where:
            lines.append("Changes only if " + " and ".join(condition_text(call(n), r) for n, r in kind.change_only_where.items()) + ".")
        if not kind.may_change and not kind.may_create:
            lines.append("It may not propose any change.")
        if kind.may_create:
            lines.append("It may propose a new record with: " + ", ".join(map(call, kind.may_create)) + ".")
        result.append((kind.name[:1].upper() + kind.name[1:], lines))
    return result
