"""The commands of AskBeforeWrite."""

import argparse
import fcntl
import getpass
import logging
import os
import sys
from pathlib import Path

from . import log as chain
from . import policy as rules
from .errors import OdooRefused, OdooUnclear


def fail(message):
    raise SystemExit(message)


def folder():
    os.umask(0o077)
    path = Path(os.environ.get("ABW_DATA", "data"))
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def setting(name):
    return os.environ.get(name) or fail(f"{name} is missing. See .env.example")


def load_rules():
    path = os.environ.get("ABW_POLICY", "policy.yaml")
    try:
        return rules.load(path)
    except FileNotFoundError:
        fail(f"There is no rules file at {path}")
    except rules.BadPolicy as error:
        fail(f"The rules file has a mistake. {error}")


def open_desk():
    from .desk import Desk
    from .odoo import Odoo
    data, found = folder(), load_rules()
    lock = open(data / "desk.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fail("The desk is already running with this data folder")
    url, database = setting("ABW_ODOO_URL"), setting("ABW_ODOO_DATABASE")
    reader = Odoo(url, database, setting("ABW_READ_LOGIN"), setting("ABW_READ_KEY"))
    writer = Odoo(url, database, setting("ABW_WRITE_LOGIN"), setting("ABW_WRITE_KEY"))
    try:
        log = chain.Log(str(data / "log.jsonl"))
    except chain.BrokenLog as error:
        fail(f"The log is damaged, so the desk does not start. {error}. Keep the file and find out why")
    desk = Desk(found, reader, writer, log, str(data / "desk.sqlite"))
    desk.lock_file = lock
    return desk


def problems_of(desk, other_rights):
    from .rights import examine
    try:
        serie = desk.reader.version()
        problems, notes = examine(desk.policy, desk.reader, desk.writer, other_rights=other_rights)
        problems += desk.rule_problems()
    except (OdooRefused, OdooUnclear) as error:
        return [str(error)], []
    if serie != "18.0":
        notes.append(f"This was tested with Odoo 18.0 only. This is {serie}.")
    return problems, notes


def run_desk(_):
    import uvicorn

    from .logins import Agents, People
    from .web import build
    logging.basicConfig(level=logging.WARNING)
    desk = open_desk()
    problems, notes = problems_of(desk, other_rights=False)
    for line in notes:
        print(line)
    if problems:
        fail("The desk does not start:\n" + "\n".join(f"  {line}" for line in problems))
    host, port = os.environ.get("ABW_HOST", "127.0.0.1"), int(os.environ.get("ABW_PORT", "8325"))
    hosts = set(os.environ.get("ABW_PAGE_HOSTS", f"127.0.0.1:{port},localhost:{port}").split(","))
    desk.log.add("desk started", "desk", rules=desk.policy.mark)
    print(f"The desk is open. Approval page: http://{sorted(hosts)[0]}", flush=True)
    app = build(desk, People(folder() / "people.json"), Agents(folder() / "agents.json"), hosts, os.environ.get("ABW_HTTPS") == "1")
    uvicorn.run(app, host=host, port=port, log_level="warning", server_header=False, proxy_headers=False)


def run_check(_):
    desk = open_desk()
    problems, notes = problems_of(desk, other_rights=True)
    for line in notes + problems:
        print(line)
    print("Not ready." if problems else "Ready. The rules fit this Odoo.")
    return 1 if problems else 0


def run_explain(_):
    for heading, lines in rules.explain(load_rules()):
        print(heading)
        for line in lines:
            print("  " + line)


def run_verify(arguments):
    """Check the chain, and compare the stored contents with the fingerprints in the log."""
    import sqlite3
    data = folder()
    try:
        entries = chain.check(str(data / "log.jsonl"))
    except chain.BrokenLog as error:
        print(f"The log was damaged or changed. {error}.")
        return 1
    if arguments.expect:
        number, _, mark = arguments.expect.partition(":")
        if not number.isdigit() or not 1 <= int(number) <= len(entries) or len(mark) < 12 or not entries[int(number) - 1]["fingerprint"].startswith(mark):
            print("The log does not contain the entry you noted earlier. It was shortened or written again.")
            return 1
        print(f"The entry you noted earlier, number {number}, is still in its place.")
    database, bad, erased = data / "desk.sqlite", [], 0
    if database.exists():
        db = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
        stored = {row[0]: row[1:] for row in db.execute("SELECT id, content, salt, mark FROM proposals")}
        logged = {e["details"]["proposal"]: e["details"]["content"] for e in entries if e["event"] == "proposed"}
        for number in sorted(set(stored) | set(logged)):
            content, salt, mark = stored.get(number, (None, None, None))
            if mark is None or logged.get(number) != mark or (content and chain.fingerprint(salt + content) != mark):
                bad.append(number)
            erased += content is None and mark is not None
    if bad:
        print("These proposals no longer match the log: " + ", ".join(map(str, bad)))
        return 1
    ended = {e["details"].get("proposal") for e in entries if e["event"] in ("done", "failed", "unclear")}
    open_ones = [e["details"]["proposal"] for e in entries if e["event"] == "approved" and e["details"]["proposal"] not in ended]
    if open_ones:
        print("Approved, but without a result in the log. Please look in Odoo: " + ", ".join(map(str, open_ones)))
    print(f"The log is in order: {len(entries)} entries, no gap and no changed line."
          + (f" The contents of {erased} old proposals were erased on purpose." if erased else ""))
    if entries:
        print(f"To notice later if entries are removed from the end, note this somewhere else: {len(entries)}:{entries[-1]['fingerprint'][:16]}")
    return 0


def run_add_person(arguments):
    from .logins import People
    password = os.environ.get("ABW_NEW_PASSWORD") or getpass.getpass(f"New password for {arguments.name}: ")
    try:
        People(folder() / "people.json").add(arguments.name, password)
    except ValueError as error:
        fail(str(error))
    print(f"{arguments.name} can now sign in and decide.")


def run_add_agent(arguments):
    from .logins import Agents
    print(Agents(folder() / "agents.json").add(arguments.name))
    print("This is the token for the agent. It is shown only once.", file=sys.stderr)


def run_erase(arguments):
    print(f"Erased the contents of {open_desk().erase(arguments.days)} proposals. The log stays complete.")


def run_agent(_):
    from .agent import main as agent_main
    agent_main()


def main():
    parser = argparse.ArgumentParser(prog="askbeforewrite", description="An AI agent may read and propose in Odoo. A person decides.")
    commands = parser.add_subparsers(required=True, metavar="command")
    for name, action, text in [
            ("desk", run_desk, "run the desk with the approval page"), ("agent", run_agent, "run the MCP server for the agent"),
            ("check", run_check, "ask Odoo whether the rules and the two logins are right"),
            ("explain", run_explain, "print the rules in plain sentences"), ("verify", run_verify, "check the log"),
            ("add-person", run_add_person, "add a person who may decide, or set a new password"),
            ("add-agent", run_add_agent, "create a token for an agent"),
            ("erase", run_erase, "erase the contents of old, finished proposals")]:
        command = commands.add_parser(name, help=text, description=text)
        command.set_defaults(action=action)
        if name.startswith("add"):
            command.add_argument("name")
        if name == "verify":
            command.add_argument("--expect", metavar="NUMBER:FINGERPRINT", help="an entry you noted earlier")
        if name == "erase":
            command.add_argument("--days", type=int, required=True, help="only proposals decided at least this many days ago")
    arguments = parser.parse_args()
    raise SystemExit(arguments.action(arguments) or 0)
