"""Everything the desk must refuse. These tests save nothing in Odoo, so they can run next to the others."""

import threading
import time

import pytest

from askbeforewrite import log as chain
from askbeforewrite.desk import NotPossible
from askbeforewrite.errors import Refused

A = "test agent"
BANK = "DE89370400440532013000"


def one(desk, kind, record, **extra):
    return desk.search(A, kind, [{"field": "id", "how": "is", "value": record}], **extra)["records"]


def approve(desk, answer, person="Mara Muster"):
    return desk.approve(person, answer["proposal"], desk.proposal(answer["proposal"])["mark"])


def events(desk):
    return [e["event"] for e in chain.check(desk.log.path)]


def test_reads_only_open_fields_and_open_records(still_desk, ids):
    found = one(still_desk, "customer", ids["wende"])[0]
    assert set(found) == {"id", "name", "street", "zip", "city", "phone", "email", "comment"}
    assert "text_from_record" in found["comment"]
    assert one(still_desk, "customer", ids["hidden"]) == []
    names = [r["name"] for r in still_desk.search(A, "customer")["records"]]
    assert "Fahrradhaus Wende" in names and "Private Contact Example" not in names


@pytest.mark.parametrize("fields", [["vat"], ["name", "bank_ids"], ["parent_id.name"], ["write_uid"], ["signup_token"]])
def test_closed_fields_cannot_be_read(still_desk, fields):
    with pytest.raises(Refused, match="Not open"):
        still_desk.search(A, "customer", fields=fields)


@pytest.mark.parametrize("kind", ["res.partner", "res.users", "user", "", "Customer"])
def test_closed_kinds(still_desk, kind):
    with pytest.raises(Refused, match="not open"):
        still_desk.search(A, kind)


@pytest.mark.parametrize("kind, item", [
    ("customer", {"field": "vat", "how": "contains", "value": "DE"}),
    ("customer", {"field": "customer_rank", "how": "is", "value": 0}),
    ("customer", {"field": "bank_ids.acc_number", "how": "contains", "value": "DE"}),
    ("customer", {"field": "display_name", "how": "contains", "value": "DE"}),
    ("supplier bill", {"field": "partner_id", "how": "contains", "value": "rechnung@"}),
    ("supplier bill", {"field": "partner_id", "how": "is", "value": "rechnung@speichenwerk.example"}),
    ("customer", {"field": "name", "how": "=ilike", "value": "%"}),
    ("customer", {"field": "name", "how": "is", "value": ["a"]}),
    ("customer", {"field": "name", "how": "is", "value": "a", "or": 1}),
])
def test_filters_cannot_be_used_to_guess_closed_values(still_desk, kind, item):
    with pytest.raises(Refused):
        still_desk.search(A, kind, [item])


def test_odoo_would_really_leak_through_a_name_filter(reader):
    """Why linked records can only be filtered by id: Odoo finds the supplier by its e-mail address."""
    assert reader.call("account.move", "search_count", [["partner_id", "ilike", "rechnung@speichenwerk"]]) > 0


@pytest.mark.parametrize("order", ["vat", "name; drop table", "partner_id.name", "name desc, vat"])
def test_order_cannot_be_used_to_guess(still_desk, order):
    with pytest.raises(Refused):
        still_desk.search(A, "customer", order=order)


def test_size_limits(make_still_desk):
    desk = make_still_desk({"records_per_read: 20": "records_per_read: 2", "records_per_day: 1000": "records_per_day: 3"})
    assert len(desk.search(A, "customer", limit=500)["records"]) == 2
    assert len(desk.search(A, "customer")["records"]) == 1
    with pytest.raises(Refused, match="used up"):
        desk.search(A, "customer")


def test_too_many_calls(make_still_desk):
    desk = make_still_desk({"  waiting_at_once: 5": "  calls_per_minute: 3\n  waiting_at_once: 5"})
    for _ in range(3):
        desk.count_call(A)
    for _ in range(20):
        with pytest.raises(Refused, match="Too many"):
            desk.count_call(A)
    assert events(desk).count("refused") == 1


@pytest.mark.parametrize("values", [{"name": "A", "vat": "DE1"}, {"name": "A", "customer_rank": 0}, {"name": "x" * 81}, {}])
def test_new_record_outside_the_rules(still_desk, values):
    with pytest.raises(Refused):
        still_desk.propose_new(A, "customer", values, "x")


def test_no_new_record_where_the_rules_have_none(still_desk):
    with pytest.raises(Refused, match="may not be proposed"):
        still_desk.propose_new(A, "bank account", {"acc_number": BANK}, "x")


@pytest.mark.parametrize("price, message", [
    (1, "below 10"), (6000, "above 5000"), (1400, "10 percent"), (1000, "10 percent"), ("1200", "plain number"),
    (True, "plain number"), (float("nan"), "plain number"), (float("inf"), "plain number"), (None, "emptied"), (-1190, "below"),
])
def test_wrong_prices(still_desk, ids, price, message):
    with pytest.raises(Refused, match=message):
        still_desk.propose_change(A, "product", ids["trekking"], {"list_price": price}, "x")
    assert still_desk.proposals(True) == []


@pytest.mark.parametrize("changes", [{"vat": "1"}, {"name": "New"}, {"phone": "1", "user_ids": [1]}, {"comment": "x"}, {}, [1], None])
def test_closed_fields_cannot_be_proposed(still_desk, ids, changes):
    with pytest.raises(Refused):
        still_desk.propose_change(A, "customer", ids["wende"], changes, "x")


@pytest.mark.parametrize("changes", [{"phone": "a\u202eb"}, {"phone": "1\u200b2"}, {"phone": "1\n2"}, {"phone": {"a": 1}}, {"phone": "  "},
                                     {"phone": "x" * 1001}])
def test_strange_texts_are_refused(still_desk, ids, changes):
    with pytest.raises(Refused):
        still_desk.propose_change(A, "customer", ids["wende"], changes, "x")


def test_records_outside_the_rules_cannot_be_changed(still_desk, ids):
    for number in (ids["hidden"], ids["supplier"], 99999999, True, "12", [ids["wende"]]):
        with pytest.raises(Refused):
            still_desk.propose_change(A, "customer", number, {"phone": "+49 1 234567"}, "x")


def test_number_of_waiting_proposals(still_desk, ids):
    for number in range(5):
        still_desk.propose_change(A, "customer", ids["wende"], {"phone": f"+49 30 55501{number}0"}, "x")
    with pytest.raises(Refused, match="already waiting"):
        still_desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550177"}, "x")
    assert still_desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550100"}, "again")["note"].startswith("The same")


def test_proposals_per_day_cannot_be_reset_by_rejecting(make_still_desk, ids):
    desk = make_still_desk({"proposals_per_day: 30": "proposals_per_day: 2"})
    for number in range(2):
        answer = desk.propose_change(A, "customer", ids["wende"], {"phone": f"+49 30 55501{number}0"}, "x")
        desk.reject("Mara Muster", answer["proposal"], desk.proposal(answer["proposal"])["mark"])
    with pytest.raises(Refused, match="today"):
        desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550177"}, "x")


def test_value_that_was_not_read_anywhere(still_desk, ids):
    one(still_desk, "customer", ids["wende"])
    answer = still_desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 40 1234567"}, "x")
    assert still_desk.proposal(answer["proposal"])["content"]["rows"][0]["source"]["found"] is False


def test_what_one_agent_read_says_nothing_about_another(still_desk, ids):
    one(still_desk, "customer", ids["wende"])
    answer = still_desk.propose_change("other agent", "customer", ids["wende"], {"phone": "+49 30 5550199"}, "x")
    assert still_desk.proposal(answer["proposal"])["content"]["rows"][0]["source"]["found"] is False
    with pytest.raises(Refused):
        still_desk.status(A, answer["proposal"])


def test_look_alike_letters_are_pointed_out(still_desk, ids):
    answer = still_desk.propose_change(A, "customer", ids["wende"], {"email": "k\u043entakt@fahrradhaus-wende.example"}, "x")
    assert "alphabets" in still_desk.proposal(answer["proposal"])["content"]["rows"][0]["warnings"][0]


def test_pages_and_agent_at_the_same_time(still_desk, ids):
    """Several people and agents share one still_desk. Nobody may get an error or a half answer."""
    number, errors = still_desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550199"}, "x")["proposal"], []

    def look():
        try:
            for _ in range(200):
                assert still_desk.proposal(number)["content"]["title"] == "Fahrradhaus Wende"
                assert len(still_desk.proposals(True)) == 1
                assert still_desk.status(A, number)["state"] == "waiting"
        except Exception as error:
            errors.append(repr(error))
    threads = [threading.Thread(target=look) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []


def test_wrong_mark(still_desk, ids):
    answer = still_desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550199"}, "x")
    with pytest.raises(NotPossible):
        still_desk.approve("Mara Muster", answer["proposal"], "")


def test_old_proposal_ends(still_desk, ids):
    answer = still_desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550199"}, "x")
    still_desk.db.execute("UPDATE proposals SET ends=?", (time.time() - 1,))
    with pytest.raises(NotPossible, match="expired"):
        approve(still_desk, answer)


def test_desk_stopped_in_the_middle(make_still_desk, ids):
    desk = make_still_desk()
    answer = desk.propose_change(A, "customer", ids["wende"], {"phone": "+49 30 5550199"}, "x")
    desk.db.execute("UPDATE proposals SET state='running'")
    assert make_still_desk().status(A, answer["proposal"])["state"] == "unclear"
