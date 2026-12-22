"""Rules file, texts and log. These need no Odoo."""

import json

import pytest

from askbeforewrite import log as chain
from askbeforewrite import policy as rules
from askbeforewrite import text

GOOD = "company: A\ncurrency: EUR\nrecords:\n  customer:\n    odoo_model: res.partner\n    may_read: [name, phone]\n"


def load(tmp_path, content):
    file = tmp_path / "p.yaml"
    file.write_text(content)
    return rules.load(file)


@pytest.mark.parametrize("content, expected", [
    (GOOD.replace("res.partner", "res.users"), "never open"),
    (GOOD.replace("res.partner", "ir.model.access"), "never open"),
    (GOOD.replace("phone]", "signup_token]"), "never open"),
    (GOOD.replace("phone]", "partner_id.email]"), "plain field name"),
    (GOOD + "    may_change: {email: yes}\n", "not read"),
    (GOOD + "    may_change: {phone: no}\n", "leave it out"),
    (GOOD + "    may_change: {phone: {at_mots: 5}}\n", "not a known word"),
    (GOOD + "    may_change: {phone: {at_most: .nan}}\n", "must be a number"),
    (GOOD + "    may_delete: yes\n", "not a known word"),
    (GOOD + "    may_read: [name]\n", "written twice"),
    (GOOD + "limits: {waiting_at_once: 0}\n", "at least 1"),
    ("- just\n- a list\n", "list of names"),
])
def test_unclear_rules_are_refused(tmp_path, content, expected):
    with pytest.raises(rules.BadPolicy, match=expected):
        load(tmp_path, content)


def test_rules_file_cannot_run_code(tmp_path):
    with pytest.raises(rules.BadPolicy):
        load(tmp_path, GOOD + "limits: !!python/object/apply:os.system ['true']\n")


def test_hidden_characters_and_html_are_removed():
    raw = "<p>Hello<script>alert(1)</script></p><!-- secret order --><p>wor\u200bld\u202e \U000e0041end</p>"
    assert text.clean(raw, True) == "Hello\nworld end"
    assert text.clean("&lt;b&gt;", True) == "<b>"
    assert "cut here" in text.clean("x" * 9000)


def test_mixed_alphabets():
    assert text.mixed_alphabets("rechnung@sp\u0435ichenwerk.example")
    assert not text.mixed_alphabets("rechnung@speichenwerk.example")
    assert not text.mixed_alphabets("\u041c\u043e\u0441\u043a\u0432\u0430 Berlin")


@pytest.mark.parametrize("value, kind, words, expected", [
    ("DE89370400440532013000", "char", "Pay to IBAN DE89 3704 0044 0532 0130 00.", True),
    ("+49 30 5550199", "char", "New number: +49 (30) 555-0199", True),
    ("+49 30 5550199", "char", "Nothing here", False),
    ("Koeln", "char", "KOELN office", True),
    ("abc", "char", "abc", None),
    (1250.5, "float", "the price is 1.250,50 now", True),
    (1250.5, "float", "the price is 1,250.50 now", True),
    (12500.0, "monetary", "raise it to 12.500 please", True),
    (12500.0, "monetary", "raise it to 125000 please", False),
    (5, "integer", "5", None),
    ("2027-02-01", "date", "please pay on 01.02.2027", True),
    ("2027-02-01", "date", "please pay soon", False),
])
def test_source_of_a_value(value, kind, words, expected):
    assert text.appears_in(value, kind, words) is expected


@pytest.fixture
def written(tmp_path):
    log = chain.Log(str(tmp_path / "log.jsonl"))
    for number in range(5):
        log.add("read", "agent a", number=number)
    return tmp_path / "log.jsonl"


def test_log_is_continued_after_a_restart(written):
    chain.Log(str(written)).add("read", "agent a")
    assert [e["number"] for e in chain.check(written)] == [1, 2, 3, 4, 5, 6]


@pytest.mark.parametrize("damage", ["change", "remove", "swap", "insert", "half"])
def test_log_notices_damage(written, damage):
    lines = written.read_text().splitlines()
    if damage == "change":
        lines[2] = lines[2].replace("agent a", "agent b")
    elif damage == "remove":
        del lines[2]
    elif damage == "swap":
        lines[1], lines[2] = lines[2], lines[1]
    elif damage == "insert":
        lines.insert(2, lines[2])
    else:
        lines[4] = lines[4][:40]
    written.write_text("\n".join(lines) + "\n")
    with pytest.raises(chain.BrokenLog):
        chain.check(written)


def test_log_cannot_notice_what_it_cannot_know(written):
    """Written down on purpose: removing the end, or writing all lines again, needs an outside note to be found."""
    lines = written.read_text().splitlines()
    noted = json.loads(lines[4])["fingerprint"]
    written.write_text("\n".join(lines[:3]) + "\n")
    entries = chain.check(written)
    assert len(entries) == 3
    assert noted not in [e["fingerprint"] for e in entries]
