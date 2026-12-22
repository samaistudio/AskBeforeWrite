"""Two doors in one program: /agent for the agent's token, everything else for people with a login.

The token opens nothing on the pages, and a person's login opens nothing under /agent.
"""

import hmac
import json
import logging
import secrets
import time
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .desk import NotPossible
from .errors import OdooRefused, OdooUnclear, Refused
from .log import BrokenLog, check
from .policy import explain

HERE = Path(__file__).parent
COOKIE = "askbeforewrite"
SESSION_HOURS = 8
STATES = {"waiting": "Waiting", "running": "Running now", "done": "Approved and saved", "rejected": "Rejected",
          "outdated": "Approved, but not run", "expired": "Ended without a decision", "failed": "Approved, but Odoo refused",
          "unclear": "Please check in Odoo"}
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin", "Cache-Control": "no-store",
    "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin",
}
logger = logging.getLogger("askbeforewrite")


def moment(stamp):
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(stamp)) if stamp else ""


class Guard:
    """Checks host, size and origin before anything else, and adds the security headers."""

    def __init__(self, app, hosts):
        self.app, self.hosts = app, hosts

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope["headers"]}

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                message["headers"] = [*message["headers"], *((k.lower().encode(), v.encode()) for k, v in HEADERS.items())]
            await send(message)

        problem = None
        if headers.get("host") not in self.hosts:
            problem = (421, "This address is not known here")
        elif scope["method"] not in ("GET", "HEAD", "POST"):
            problem = (405, "Not possible")
        elif scope["method"] == "POST":
            length = headers.get("content-length", "")
            if not length.isdigit() or int(length) > 65536:
                problem = (413, "Too long")
            elif not scope["path"].startswith("/agent/"):
                origin = headers.get("origin", "")
                if origin.split("://")[-1] != headers["host"] or headers.get("sec-fetch-site", "same-origin") != "same-origin":
                    problem = (403, "This did not come from the approval page")
        if problem:
            return await JSONResponse({"refused": problem[1]}, problem[0])(scope, receive, send_with_headers)
        return await self.app(scope, receive, send_with_headers)


def build(desk, people, agents, hosts, https=False):
    pages = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=True, undefined=StrictUndefined,
                        trim_blocks=True, lstrip_blocks=True)
    pages.filters["moment"] = moment
    sessions = {}

    # The agent's door

    async def agent_call(request):
        words = request.headers.get("authorization", "").split(" ")
        agent = agents.name(words[1]) if len(words) == 2 and words[0] == "Bearer" else None
        if not agent:
            return JSONResponse({"refused": "This token is not known"}, 401)
        try:
            data = json.loads(await request.body(), parse_constant=lambda _: None)
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return JSONResponse({"refused": "The request must be a JSON object"}, 400)
        return await run_in_threadpool(answer, agent, request.path_params["action"], data)

    def answer(agent, action, data):
        kind = data.get("kind") if isinstance(data.get("kind"), str) else ""
        try:
            desk.count_call(agent)
            if action == "rules":
                result = {"company": desk.policy.company, "kinds": list(desk.policy.kinds),
                          "rules": {heading: lines for heading, lines in explain(desk.policy)}}
            elif action == "search":
                result = desk.search(agent, kind, data.get("filters"), data.get("fields"), data.get("order"),
                                     data.get("limit"), data.get("skip") or 0)
            elif action == "change":
                result = desk.propose_change(agent, kind, data.get("record_id"), data.get("changes"), data.get("reason"))
            elif action == "new":
                result = desk.propose_new(agent, kind, data.get("values"), data.get("reason"))
            elif action == "status":
                result = desk.status(agent, data.get("proposal"))
            else:
                raise Refused("There is no such action")
            return JSONResponse(result)
        except Refused as error:
            if not str(error).startswith("Too many calls"):
                record = data.get("record_id")
                desk.refused(agent, str(error)[:300], action=action[:20], kind=kind[:60], record=record if isinstance(record, int) else None)
            return JSONResponse({"refused": str(error)}, 422)
        except OdooRefused as error:
            logger.warning("Odoo refused a request from agent %s: %s", agent, error)
            desk.refused(agent, "Odoo refused the request", action=action[:20], kind=kind[:60])
            return JSONResponse({"refused": "Odoo did not accept this request"}, 502)
        except OdooUnclear:
            return JSONResponse({"refused": "Odoo does not answer at the moment"}, 503)

    # The door for people

    def session(request):
        found = sessions.get(request.cookies.get(COOKIE, ""))
        if found and found["ends"] > time.time() and found["name"] in people.names():
            return found
        return None

    def page(name, status=200, person=None, **values):
        return HTMLResponse(pages.get_template(name).render(
            person=person, company=desk.policy.company, states=STATES, last=desk.log.last, count=desk.log.number, **values), status)

    def for_people(handler):
        async def wrapped(request):
            current = session(request)
            if not current:
                return RedirectResponse("/login", 303)
            form = {}
            if request.method == "POST":
                form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
                if not hmac.compare_digest(form.get("check", "").encode(), current["check"].encode()):
                    return page("message.html", 403, current, heading="Please try again", text="The page was too old.")
            return await run_in_threadpool(handler, request, current, form)
        return wrapped

    async def login(request):
        if request.method == "GET":
            return page("login.html", wrong=None)
        form = await request.form()
        name, password = str(form.get("name", ""))[:80], str(form.get("password", ""))
        if await run_in_threadpool(people.check, name, password):
            for key in [k for k, v in sessions.items() if v["ends"] < time.time()]:
                sessions.pop(key, None)
            key = secrets.token_urlsafe(32)
            sessions[key] = {"name": name, "check": secrets.token_urlsafe(24), "ends": time.time() + SESSION_HOURS * 3600}
            desk.log.add("signed in", name)
            response = RedirectResponse("/", 303)
            response.set_cookie(COOKIE, key, httponly=True, samesite="strict", secure=https, max_age=SESSION_HOURS * 3600)
            return response
        known = name in people.names()
        desk.log.add("sign in failed", name if known else "unknown name")
        return page("login.html", 401, wrong="Too many wrong tries. Please wait five minutes." if people.locked(name)
                    else "Name or password is not right.")

    @for_people
    def logout(request, current, form):
        sessions.pop(request.cookies.get(COOKIE, ""), None)
        response = RedirectResponse("/login", 303)
        response.delete_cookie(COOKIE)
        return response

    @for_people
    def waiting(request, current, form):
        return page("list.html", person=current, heading="Waiting for a decision", proposals=desk.proposals(True), tab="waiting")

    @for_people
    def decided(request, current, form):
        return page("list.html", person=current, heading="Decided", proposals=desk.proposals(False), tab="decided")

    def show(current, number, problem=None, status=200):
        desk.expire()
        found = desk.proposal(number)
        if not found:
            return page("message.html", 404, current, heading="Not found", text="There is no such proposal.")
        return page("proposal.html", status, current, p=found, problem=problem, tab="waiting" if found["state"] == "waiting" else "decided",
                    password_again=found["state"] == "waiting" and desk.needs_password(found))

    @for_people
    def proposal(request, current, form):
        return show(current, request.path_params["number"])

    @for_people
    def decide(request, current, form):
        number, mark = request.path_params["number"], form.get("mark", "")
        try:
            if form.get("decision") == "reject":
                desk.reject(current["name"], number, mark, form.get("note", ""))
            elif form.get("decision") == "approve":
                found = desk.proposal(number)
                if found and found["state"] == "waiting" and desk.needs_password(found):
                    if not people.check(current["name"], form.get("password", "")):
                        desk.log.add("password again failed", current["name"], proposal=number)
                        return show(current, number, "Too many wrong tries. Please wait five minutes." if people.locked(current["name"])
                                    else "The password is not right. Nothing was done.", 401)
                desk.approve(current["name"], number, mark)
            else:
                return show(current, number, "Please choose approve or reject.", 400)
        except NotPossible as error:
            return show(current, number, str(error), 409)
        return RedirectResponse(f"/proposal/{number}", 303)

    @for_people
    def rules(request, current, form):
        return page("rules.html", person=current, parts=explain(desk.policy, desk.label), tab="rules")

    @for_people
    def log_page(request, current, form):
        try:
            entries, problem = check(desk.log.path), None
        except BrokenLog as error:
            entries, problem = [], str(error)
        return page("log.html", person=current, entries=entries[-200:][::-1], problem=problem, tab="log")

    async def broken(request, error):
        logger.error("Unexpected error", exc_info=error)
        return JSONResponse({"refused": "Something went wrong at the desk. Nothing more was done."}, 500)

    number = "/proposal/{number:int}"
    app = Starlette(routes=[
        Route("/agent/{action}", agent_call, methods=["POST"]),
        Route("/login", login, methods=["GET", "POST"]), Route("/logout", logout, methods=["POST"]),
        Route("/", waiting), Route("/decided", decided), Route("/rules", rules), Route("/log", log_page),
        Route(number, proposal, methods=["GET"]), Route(number, decide, methods=["POST"]),
        Mount("/static", StaticFiles(directory=HERE / "static")),
    ], exception_handlers={Exception: broken})
    return Guard(app, hosts)
