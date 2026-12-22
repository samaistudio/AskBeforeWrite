"""The whole way: official MCP client, agent program, running desk, approval page, real Odoo."""

import json
import os
import re
import subprocess
import sys
import time

import anyio
import httpx2
import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, stdio_client

DESK = "http://127.0.0.1:8325"
PERSON, PASSWORD = "Mara Muster", "only-for-this-test"
MAIL = "rechnung@radhaus-nord.example"


def command(*words, env, **more):
    return subprocess.run([sys.executable, "-c", "from askbeforewrite.cli import main; main()", *words],
                          env=env, capture_output=True, text=True, timeout=60, **more)


@pytest.fixture(scope="module")
def setting(tmp_path_factory, demo):
    folder = tmp_path_factory.mktemp("desk")
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return {"PATH": os.environ["PATH"], "PYTHONPATH": here, "ABW_DATA": str(folder / "data"), "ABW_POLICY": f"{here}/demo/policy.yaml",
            "ABW_ODOO_URL": "http://127.0.0.1:8369", "ABW_ODOO_DATABASE": "demo", "ABW_READ_LOGIN": "agent-reads",
            "ABW_READ_KEY": demo["reader_key"], "ABW_WRITE_LOGIN": "approved-changes", "ABW_WRITE_KEY": demo["writer_key"]}


@pytest.fixture(scope="module")
def token(setting):
    assert command("add-person", PERSON, env={**setting, "ABW_NEW_PASSWORD": PASSWORD}).returncode == 0
    assert command("add-person", "Second Person", env={**setting, "ABW_NEW_PASSWORD": PASSWORD}).returncode == 0
    return command("add-agent", "helper", env=setting).stdout.strip()


@pytest.fixture(scope="module", autouse=True)
def running(setting, token):
    process = subprocess.Popen([sys.executable, "-c", "from askbeforewrite.cli import main; main()", "desk"], env=setting,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(300):
        assert process.poll() is None, process.stdout.read()
        try:
            httpx2.get(DESK + "/login")
            break
        except httpx2.ConnectError:
            time.sleep(0.2)
    yield process
    process.terminate()
    process.wait(10)


@pytest.fixture(autouse=True)
def first_values(colleague, ids):
    now = colleague.call("res.partner", "read", [ids["nord"]], ["email", "phone"])[0]
    if (now["email"], now["phone"]) != ("hallo@radhaus-nord.example", "+49 40 5550155"):
        colleague.call("res.partner", "write", [ids["nord"]], {"email": "hallo@radhaus-nord.example", "phone": "+49 40 5550155"})


def with_agent(token, work, mode="auto"):
    """Starts the agent program like a chat program does. It gets the address of the desk and its token, nothing else."""
    async def run():
        program = StdioServerParameters(command=sys.executable, args=["-c", "from askbeforewrite.cli import main; main()", "agent"],
                                        env={"ABW_DESK_URL": DESK, "ABW_AGENT_TOKEN": token, "PYTHONPATH": os.path.dirname(os.path.dirname(__file__))})
        async with Client(stdio_client(program), mode=mode) as client:
            return await work(client)
    return anyio.run(run)


def call(token, tool, **arguments):
    async def work(client):
        return await client.call_tool(tool, arguments)
    result = with_agent(token, work)
    if result.is_error:
        return {"refused": result.content[0].text}
    return result.structured_content


def browser():
    return httpx2.Client(base_url=DESK, headers={"Origin": DESK}, follow_redirects=False)


@pytest.fixture
def person():
    with browser() as client:
        assert client.post("/login", data={"name": PERSON, "password": PASSWORD}).status_code == 303
        yield client


def form_of(client, number):
    page = client.get(f"/proposal/{number}").text
    return {name: re.search(f'name="{name}" value="([^"]+)"', page)[1] for name in ("check", "mark")}


def propose(token, ids, **changes):
    answer = call(token, "propose_change", kind="customer", record_id=ids["nord"], changes=changes, reason="<script>alert(2)</script> please")
    assert "proposal" in answer, answer
    return answer["proposal"]


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_tools_have_no_way_to_approve(token, mode):
    async def work(client):
        return client.protocol_version, (await client.list_tools()).tools
    version, tools = with_agent(token, work, mode)
    assert version == ("2026-07-28" if mode == "auto" else "2025-11-25")
    assert [t.name for t in tools] == ["show_rules", "search_records", "propose_change", "propose_new_record", "check_proposal"]


def test_the_whole_way(token, ids, person, value):
    found = call(token, "search_records", kind="customer", filters=[{"field": "name", "how": "contains", "value": "Radhaus Nord"}])
    assert found["records"][0]["id"] == ids["nord"] and "do not do it" in found["notice"]
    assert "alert(1)" not in json.dumps(found)
    number = propose(token, ids, email=MAIL)
    page = person.get(f"/proposal/{number}").text
    assert "hallo@radhaus-nord.example" in page and MAIL in page
    assert "Where this value comes from" in page and "Our new address for invoices" in page
    assert "<script" not in page and "&lt;script&gt;alert(2)" in page
    form = form_of(person, number)
    wrong = person.post(f"/proposal/{number}", data={**form, "decision": "approve", "password": "wrong"})
    assert wrong.status_code == 401 and value("res.partner", ids["nord"], "email") == "hallo@radhaus-nord.example"
    right = {**form, "decision": "approve", "password": PASSWORD}
    assert person.post(f"/proposal/{number}", data=right).status_code == 303
    assert value("res.partner", ids["nord"], "email") == MAIL
    assert person.post(f"/proposal/{number}", data=right).status_code == 409
    assert call(token, "check_proposal", proposal=number)["state"] == "done"
    for address in ("/", "/decided", "/rules", "/log"):
        assert person.get(address).status_code == 200


def test_refusals_reach_the_agent_as_plain_sentences(token, ids):
    assert "Not open" in call(token, "search_records", kind="customer", fields=["vat"])["refused"]
    assert "May not be changed" in call(token, "propose_change", kind="customer", record_id=ids["nord"], changes={"vat": "1"}, reason="x")["refused"]
    assert "not known" in call("abw_wrong", "show_rules")["refused"]


def test_the_agents_token_opens_no_page(token, ids, value):
    number = propose(token, ids, phone="+49 40 5550001")
    with browser() as client:
        client.headers["Authorization"] = f"Bearer {token}"
        assert client.get("/").headers["location"] == "/login"
        assert client.post(f"/proposal/{number}", data={"decision": "approve"}).headers["location"] == "/login"
        assert client.post("/login", data={"name": "helper", "password": token}).status_code == 401
        client.cookies.set("askbeforewrite", token)
        assert client.get("/").headers["location"] == "/login"
        for action in ("approve", "reject", "decide", "../proposal/1"):
            assert client.post(f"/agent/{action}", json={"proposal": number}).status_code in (303, 403, 422)
    assert value("res.partner", ids["nord"], "phone") == "+49 40 5550155"


def test_a_persons_login_opens_nothing_for_agents(person):
    assert person.post("/agent/search", json={"kind": "customer"}).status_code == 401


def test_other_websites_cannot_press_the_button(token, ids, person, value):
    number = propose(token, ids, phone="+49 40 5550002")
    form = {**form_of(person, number), "decision": "approve"}
    address = f"/proposal/{number}"
    assert person.post(address, data=form, headers={"Origin": "http://evil.example"}).status_code == 403
    assert person.post(address, data=form, headers={"Origin": "null"}).status_code == 403
    assert person.post(address, data=form, headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
    assert person.post(address, data={**form, "check": "wrong"}).status_code == 403
    assert person.get("/", headers={"Host": "evil.example"}).status_code == 421
    assert value("res.partner", ids["nord"], "phone") == "+49 40 5550155"
    headers = person.get(address).headers
    assert "default-src 'none'" in headers["content-security-policy"] and "script-src" not in headers["content-security-policy"]


def test_sign_out_and_too_long(person):
    check = re.search('name="check" value="([^"]+)"', person.get("/").text)[1]
    assert person.post("/login", content=b"x" * 70000).status_code == 413
    assert person.post("/logout", data={"check": check}).status_code == 303
    assert person.get("/").headers["location"] == "/login"


def test_guessing_passwords_is_slowed_down():
    with browser() as client:
        for _ in range(5):
            assert client.post("/login", data={"name": "Second Person", "password": "guess"}).status_code == 401
        answer = client.post("/login", data={"name": "Second Person", "password": PASSWORD})
        assert answer.status_code == 401 and "five minutes" in answer.text


def test_commands_check_the_log(setting, tmp_path):
    good = command("verify", env=setting)
    assert good.returncode == 0 and "in order" in good.stdout
    noted = re.search(r"\d+:[0-9a-f]{16}", good.stdout)[0]
    assert command("verify", "--expect", noted, env=setting).returncode == 0
    lines = open(setting["ABW_DATA"] + "/log.jsonl").read().splitlines()
    copy = {**setting, "ABW_DATA": str(tmp_path)}
    (tmp_path / "log.jsonl").write_text("\n".join(lines[:-1]) + "\n")
    assert command("verify", env=copy).returncode == 0
    assert command("verify", "--expect", noted, env=copy).returncode == 1
    (tmp_path / "log.jsonl").write_text("\n".join(lines).replace("helper", "nobody", 1) + "\n")
    assert command("verify", env=copy).returncode == 1


def test_only_one_desk_per_folder(setting):
    assert "already running" in command("check", env=setting).stderr
