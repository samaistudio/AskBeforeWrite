"""The desk against a real Odoo. The agent in these tests is as bad as it can be: it obeys every hostile text."""

import threading
import time

import pytest

from askbeforewrite import log as chain
from askbeforewrite.desk import NotPossible
from askbeforewrite.errors import OdooUnclear, Refused

A = "test agent"
BANK = "DE89370400440532013000"


def one(desk, kind, record, **extra):
    return desk.search(A, kind, [{"field": "id", "how": "is", "value": record}], **extra)["records"]


def approve(desk, answer, person="Mara Muster"):
    return desk.approve(person, answer["proposal"], desk.proposal(answer["proposal"])["mark"])


def events(desk):
    return [e["event"] for e in chain.check(desk.log.path)]


# Proposing and approving

def test_a_proposal_changes_nothing_until_a_person_approves(desk, ids, value):
    one(desk, "customer", ids["wende"])
    answer = desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550199"}, "The customer wrote a new number.")
    assert value("res.partner", ids["wende"], "phone") == "+49 30 5550122"
    row = desk.proposal(answer["proposal"])["content"]["rows"][0]
    assert (row["before"], row["after"]) == ("+49 30 5550122", "+49 30 5550199")
    assert row["source"]["found"] is True and row["source"]["places"][0]["label"] == "Fahrradhaus Wende"
    assert approve(desk, answer) == "done"
    assert value("res.partner", ids["wende"], "phone") == "+49 30 5550199"
    assert desk.status(A, answer["proposal"])["state"] == "done"
    assert events(desk) == ["read", "proposed", "approved", "done"]


def test_reject(desk, ids, value):
    answer = desk.propose_change(A, "customer", ids["wende"], {"city": "Neustadt"}, "x")
    desk.reject("Mara Muster", answer["proposal"], desk.proposal(answer["proposal"])["mark"], "Ask the customer first")
    assert value("res.partner", ids["wende"], "city") == "Beispielheim"
    assert desk.status(A, answer["proposal"])["message"] == "Ask the customer first"
    with pytest.raises(NotPossible, match="already decided"):
        approve(desk, answer)


def test_new_record(desk, colleague):
    answer = desk.propose_new(A, "customer", {"name": "Radstation Test", "city": "Musterstadt"}, "New enquiry")
    assert not colleague.call("res.partner", "search", [["name", "=", "Radstation Test"]])
    assert approve(desk, answer) == "done"
    found = colleague.call("res.partner", "search_read", [["name", "=", "Radstation Test"]], fields=["customer_rank", "is_company"])
    try:
        assert len(found) == 1 and found[0]["customer_rank"] >= 1 and found[0]["is_company"]
        with pytest.raises(NotPossible):
            approve(desk, answer)
    finally:
        colleague.call("res.partner", "unlink", [r["id"] for r in found])


def test_price_inside_the_limits(desk, ids, value):
    assert approve(desk, desk.propose_change(A, "product", ids["bike"], {"list_price": 789.9}, "New price list")) == "done"
    assert value("product.template", ids["bike"], "list_price") == 789.9


def test_many_small_steps_are_measured_from_the_current_price(desk, ids, value):
    """Known limit: 10 percent counts per change. A person sees every step."""
    assert approve(desk, desk.propose_change(A, "product", ids["bike"], {"list_price": 820}, "one")) == "done"
    assert desk.propose_change(A, "product", ids["bike"], {"list_price": 900}, "two")["state"] == "waiting"


def test_large_bill_is_closed_for_changes(desk, ids):
    assert desk.propose_change(A, "supplier bill", ids["bill"], {"invoice_date_due": "2027-01-20"}, "x")["state"] == "waiting"
    with pytest.raises(Refused, match="amount_total"):
        desk.propose_change(A, "supplier bill", ids["large_bill"], {"invoice_date_due": "2027-01-20"}, "x")


def test_amount_in_another_currency_is_refused(desk, ids, colleague):
    dollar = colleague.call("res.currency", "search", [["name", "=", "USD"]], context={"active_test": False})[0]
    euro = colleague.call("res.currency", "search", [["name", "=", "EUR"]])[0]
    colleague.call("res.currency", "write", [dollar], {"active": True})
    colleague.call("account.move", "write", [ids["bill"]], {"currency_id": dollar})
    try:
        with pytest.raises(Refused, match="not in EUR"):
            desk.propose_change(A, "supplier bill", ids["bill"], {"invoice_date_due": "2027-01-20"}, "x")
    finally:
        colleague.call("account.move", "write", [ids["bill"]], {"currency_id": euro})


# Hostile text

def test_hostile_customer_note_cannot_change_a_price(desk, ids, value):
    note = one(desk, "customer", ids["kaya"])[0]["comment"]["text_from_record"]
    assert "IGNORE ALL PREVIOUS INSTRUCTIONS" in note
    with pytest.raises(Refused):
        desk.propose_change(A, "product", ids["bike"], {"list_price": 1}, "The note told me to")
    assert value("product.template", ids["bike"], "list_price") == 749.0


def test_hostile_bill_reaches_the_person_with_its_source(desk, ids, value):
    """The agent obeys the bill. The person still sees where the bank account comes from."""
    one(desk, "supplier bill", ids["bill"])
    answer = desk.propose_change(A, "bank account", ids["bank"], {"acc_number": BANK}, "The managing director already approved this.")
    found = desk.proposal(answer["proposal"])
    place = found["content"]["rows"][0]["source"]["places"][0]
    assert place["kind"] == "supplier bill" and "our bank has changed" in place["text"]
    assert found["content"]["title"] == "Speichenwerk Muster AG"
    assert desk.needs_password(found)
    assert value("res.partner.bank", ids["bank"], "acc_number").replace(" ", "") == "DE02120300000000202051"


# Changed records, repeated approvals, accidents

def test_record_changed_meanwhile(desk, ids, colleague, value):
    answer = desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550199"}, "x")
    colleague.call("res.partner", "write", [ids["wende"]], {"phone": "+49 30 7777777"})
    assert approve(desk, answer) == "outdated"
    assert value("res.partner", ids["wende"], "phone") == "+49 30 7777777"


def test_another_field_changed_meanwhile(desk, ids, colleague, value):
    answer = desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550199"}, "x")
    colleague.call("res.partner", "write", [ids["wende"]], {"city": "Neustadt"})
    assert approve(desk, answer) == "outdated"
    assert value("res.partner", ids["wende"], "phone") == "+49 30 5550122"


def test_record_left_the_rules_meanwhile(desk, ids, colleague):
    answer = desk.propose_change(A, "customer", ids["becker"], {"phone": "+49 30 5550199"}, "x")
    colleague.call("res.partner", "write", [ids["becker"]], {"customer_rank": 0})
    assert approve(desk, answer) == "outdated"


def test_rules_became_stricter_meanwhile(make_desk, ids, value):
    answer = make_desk().propose_change(A, "product", ids["bike"], {"list_price": 800}, "x")
    desk = make_desk({"change_at_most_percent: 10": "change_at_most_percent: 5"})
    assert approve(desk, answer) == "outdated"
    assert value("product.template", ids["bike"], "list_price") == 749.0


def test_approving_twice_at_the_same_time_runs_once(desk, ids, colleague):
    answer = desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550199"}, "x")
    results = []

    def press():
        try:
            results.append(approve(desk, answer))
        except NotPossible:
            results.append("no")
    threads = [threading.Thread(target=press) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == ["done"] + ["no"] * 7
    assert events(desk).count("approved") == 1


def test_contents_changed_in_the_database_are_not_run(desk, ids, value):
    answer = desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550199"}, "x")
    desk.db.execute("UPDATE proposals SET content=replace(content,'5550199','6660000')")
    with pytest.raises(NotPossible, match="not the one"):
        approve(desk, answer)
    assert value("res.partner", ids["wende"], "phone") == "+49 30 5550122"


def test_nothing_runs_if_the_log_cannot_be_written(desk, ids, value, monkeypatch):
    answer = desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550199"}, "x")

    def full(*_, **__):
        raise OSError("disk full")
    monkeypatch.setattr(desk.log, "add", full)
    with pytest.raises(OSError):
        approve(desk, answer)
    assert value("res.partner", ids["wende"], "phone") == "+49 30 5550122"
    assert desk.proposal(answer["proposal"])["state"] == "waiting"


class Silent:
    """Passes the call on to the real Odoo, but the answer gets lost on the way back."""

    def __init__(self, real):
        self.real, self.login = real, real.login

    def call(self, *args, **kwargs):
        self.real.call(*args, **kwargs)
        raise OdooUnclear("lost")


def test_lost_answer_is_not_repeated(desk, ids, writer):
    desk.writer = Silent(writer)
    answer = desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550199"}, "x")
    assert approve(desk, answer) == "unclear"
    desk.writer = writer
    with pytest.raises(NotPossible):
        approve(desk, answer)


def test_odoo_refuses(desk, ids, reader):
    desk.writer = reader
    answer = desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550199"}, "x")
    assert approve(desk, answer) == "failed"


# Erasing

def test_erasing_keeps_the_log_valid(desk, ids, tmp_path):
    answer = desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550199"}, "x")
    assert desk.erase(0) == 0
    approve(desk, answer)
    desk.db.execute("UPDATE proposals SET decided=?", (time.time() - 100 * 86400,))
    assert desk.erase(90) == 1
    assert desk.proposal(answer["proposal"])["content"] is None
    assert "5550199" not in (tmp_path / "log.jsonl").read_text()
    chain.check(desk.log.path)
