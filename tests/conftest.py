"""Tests against the real Odoo from demo/start.sh. Nothing in Odoo is simulated.

A "colleague" is the Odoo administrator, who changes records while a proposal waits.
"""

import json
from pathlib import Path

import pytest

from askbeforewrite import policy as rules
from askbeforewrite.desk import Desk
from askbeforewrite.log import Log
from askbeforewrite.odoo import Odoo

HERE = Path(__file__).parent
URL = "http://127.0.0.1:8369"
START = {
    "res.partner": {"wende": {"phone": "+49 30 5550122", "email": "kontakt@fahrradhaus-wende.example", "city": "Beispielheim"},
                    "kaya": {"phone": "+49 221 5550133"}, "becker": {"phone": "+49 221 5550110", "customer_rank": 1}},
    "product.template": {"bike": {"list_price": 749.0}},
    "res.partner.bank": {"bank": {"acc_number": "DE02120300000000202051"}},
    "account.move": {"bill": {"invoice_date_due": "2027-01-15"}, "large_bill": {"invoice_date_due": "2027-01-15"}},
}


@pytest.fixture(scope="session")
def demo():
    file = HERE.parent / ".demo" / "odoo.json"
    if not file.exists():
        pytest.exit("Start the demo Odoo first: demo/start.sh --odoo-only", 2)
    return json.loads(file.read_text())


@pytest.fixture(scope="session")
def ids(demo):
    return demo["ids"]


@pytest.fixture(scope="session")
def reader(demo):
    return Odoo(URL, "demo", "agent-reads", demo["reader_key"])


@pytest.fixture(scope="session")
def writer(demo):
    return Odoo(URL, "demo", "approved-changes", demo["writer_key"])


@pytest.fixture(scope="session")
def colleague(demo):
    return Odoo(URL, "demo", "admin", demo["admin_password"])


@pytest.fixture
def fresh(colleague, ids):
    """Puts every demo record back to its first values."""
    for model, records in START.items():
        for name, values in records.items():
            now = colleague.call(model, "read", [ids[name]], list(values))[0]
            if any(now[field] != value for field, value in values.items()):
                colleague.call(model, "write", [ids[name]], values)


@pytest.fixture
def make_still_desk(tmp_path, reader, writer):
    """A new desk with its own empty data folder, on the real Odoo. Does not touch the records."""
    def make(change=None, folder=tmp_path):
        text = (HERE.parent / "demo" / "policy.yaml").read_text()
        for old, new in (change or {}).items():
            assert old in text
            text = text.replace(old, new)
        file = folder / "policy.yaml"
        file.write_text(text)
        return Desk(rules.load(file), reader, writer, Log(str(folder / "log.jsonl")), str(folder / "desk.sqlite"))
    return make


@pytest.fixture
def make_desk(make_still_desk, fresh):
    return make_still_desk


@pytest.fixture
def still_desk(make_still_desk):
    return make_still_desk()


@pytest.fixture
def desk(make_desk):
    return make_desk()


@pytest.fixture
def value(colleague):
    """Reads one value straight from Odoo, past the desk."""
    return lambda model, record, field: colleague.call(model, "read", [record], [field])[0][field]
