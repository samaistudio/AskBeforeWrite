"""What the two Odoo logins can really do. These tests change no record, so they can run next to the others."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from askbeforewrite.errors import OdooRefused
from askbeforewrite.odoo import Odoo
from askbeforewrite.rights import examine

BANK = "DE89370400440532013000"


def test_odoo_itself_refuses_the_reading_login(reader, ids):
    """Even if every line of the desk were wrong, this login could not change anything."""
    for model, name, values in [("res.partner", "wende", {"phone": "1"}), ("res.partner.bank", "bank", {"acc_number": BANK}),
                                ("product.template", "bike", {"list_price": 1}), ("account.move", "bill", {"ref": "x"})]:
        with pytest.raises(OdooRefused):
            reader.call(model, "write", [ids[name]], values)
        with pytest.raises(OdooRefused):
            reader.call(model, "unlink", [ids[name]])
    with pytest.raises(OdooRefused):
        reader.call("res.users", "search_read", [])


def test_the_rights_check_passes_for_the_demo(still_desk, reader, writer):
    problems, notes = examine(still_desk.policy, reader, writer)
    assert problems == [] and still_desk.rule_problems() == []
    assert any("change nothing in all" in note for note in notes)


def test_no_answer_is_not_a_good_answer(still_desk, reader, writer):
    class Breaks:
        login, uid = reader.login, reader.uid

        def may(self, model, operation):
            raise OdooRefused("Odoo cannot be reached")
    with pytest.raises(OdooRefused):
        examine(still_desk.policy, Breaks(), writer)


def test_the_rights_check_finds_bad_logins(still_desk, demo, reader, writer):
    admin = Odoo("http://127.0.0.1:8369", "demo", "admin", demo["admin_password"])
    problems, _ = examine(still_desk.policy, writer, writer, complete=False)
    assert any("same Odoo login" in p for p in problems) and any("can change data" in p for p in problems)
    problems, _ = examine(still_desk.policy, reader, admin, complete=False)
    assert any("can delete" in p for p in problems) and any("rights or settings" in p for p in problems)


@pytest.mark.parametrize("old, new, message", [
    ("may_read: [name, list_price]", "may_read: [name, list_price, nonsense]", "no field nonsense"),
    ("may_read: [name, list_price]", "may_read: [name, list_price, seller_ids]", "not supported"),
    ("      phone: yes\n      email: {password", "      comment: yes\n      phone: yes\n      email: {password", "cannot be proposed"),
    ("move_type: {is: in_invoice}", "amount_total: {at_most: 5}", "change_only_where"),
])
def test_rules_that_do_not_fit_odoo(make_still_desk, old, new, message):
    assert any(message in p for p in make_still_desk({old: new}).rule_problems())


def test_desk_does_not_start_if_the_reading_login_can_write(demo, tmp_path):
    here = Path(__file__).parent.parent
    setting = {"PATH": os.environ["PATH"], "PYTHONPATH": str(here), "ABW_DATA": str(tmp_path), "ABW_POLICY": str(here / "demo/policy.yaml"),
               "ABW_ODOO_URL": "http://127.0.0.1:8369", "ABW_ODOO_DATABASE": "demo", "ABW_READ_LOGIN": "approved-changes",
               "ABW_READ_KEY": demo["writer_key"], "ABW_WRITE_LOGIN": "approved-changes", "ABW_WRITE_KEY": demo["writer_key"]}
    answer = subprocess.run([sys.executable, "-c", "from askbeforewrite.cli import main; main()", "desk"], env=setting,
                            capture_output=True, text=True, timeout=60)
    assert answer.returncode != 0 and "does not start" in answer.stderr and "can change data" in answer.stderr
