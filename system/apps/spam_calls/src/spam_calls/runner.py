"""Log spam calls on your phone, track repeat offenders, build TCPA lawsuit cases, and prepare FTC/FCC reports..

Services run from /home/user/workspace (the repo root). Conventions:

- Persistent state (anything written and read across runs -- cursors,
  caches, snapshots, user records): read and write it under ``DATA_DIR``
  (defined below), never a hardcoded ``data/.apps/spam-calls/`` at the
  call site. ``DATA_DIR`` defaults to ``data/.apps/spam-calls/`` but
  honors the ``SPAM_CALLS_DATA_DIR`` env var, so an editing agent can point a
  throwaway instance at a *copy* of the data instead of the live store
  (see the update-app skill). Do NOT use ``Path(__file__)``-based
  paths for state -- the bug to avoid is one process writing to
  ``/home/user/workspace/data/.apps/...`` while another reads from
  ``/home/user/workspace/system/apps/<pkg>/data/...``.
- Static assets shipped alongside this file (templates, default
  configs, bundled JSON): ``Path(__file__).parent / "assets/..."`` is
  fine and is the right pattern.
- Listen port: bind ``PORT`` (defined below), which defaults to this
  app's assigned port but honors the ``SPAM_CALLS_PORT`` env var, so
  an editing agent can boot a throwaway instance on a *spare* port
  alongside the live one (see the update-app skill). Never hardcode
  the port at the ``run_simple`` call.

This is a synchronous Flask app served by the threaded Werkzeug server.
The app owns its own browser origin (the forwarder routes
``http://spam-calls.<workspace-host>/`` straight to this port), so it serves
at ``/`` and root-absolute URLs, cookies, and service workers all work
unmodified -- nothing rewrites anything. Use ``flask_sock`` if you need
WebSockets.
"""

import base64
import hashlib
import json
import os
from pathlib import Path

from app_schema.api_schema import (
    DEFAULT_API_SCHEMA_PATH,
    RouteModels,
    RouteTable,
    SchemalessRoute,
    register_api_schema_route,
)
from app_schema.routes import error_response, model_response, parse_request_body
from flask import Flask, Response, abort, request, send_file
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.logging import setup_logging
from loguru import logger
from pydantic import Field
from werkzeug.serving import run_simple

from spam_calls import vapi
from spam_calls.store import CASE_STAGES, LOCK, Call, Persona, Settings, Store, new_call_id

# Persistent state for this app lives under DATA_DIR. It defaults to
# ``data/.apps/spam-calls/`` but is overridable via the ``SPAM_CALLS_DATA_DIR`` env var
# so a throwaway instance can run against a *copy* of the data while editing --
# see the update-app skill. Always read/write state through DATA_DIR;
# never hardcode ``data/.apps/spam-calls/`` at a call site, or the override is
# bypassed. A writing call site should ``DATA_DIR.mkdir(parents=True,
# exist_ok=True)`` before writing.
DATA_DIR = Path(os.environ.get("SPAM_CALLS_DATA_DIR", "data/.apps/spam-calls"))

# Listen port. Defaults to this app's assigned port but is overridable via
# the ``SPAM_CALLS_PORT`` env var so an editing agent can boot a throwaway
# instance on a spare port next to the live one (see the update-app skill).
# Never hardcode the port at the ``run_simple`` call, or the override is bypassed.
PORT = int(os.environ.get("SPAM_CALLS_PORT", "8080"))

# The browser-side modules the workspace shell builds and every app serves from
# its own origin: the app contract (how a page talks to the shell framing it) and
# the element context menu (the right-click menu whose last rows hand the
# clicked element to a chat). A module import is a fetch without cookies, which
# the forwarder refuses across origins, so they are served here rather than from
# the shell. Relative to the repo root the service runs from, like DATA_DIR.
SHELL_STATIC_MODULES_DIR = Path("system/apps/system_interface/imbue/system_interface/static/_static")
SHELL_STATIC_MODULE_NAMES = ('app_contract.js', 'context_menu.js')

# The script every page serves (keep it on every page): it connects the page to
# the shell, reports where the page is on the handshake so the shell can reopen
# this app's window at the same place, and installs the element context menu.
# A page visited outside the shell runs it harmlessly: nothing arrives, and the
# menu's Explain and Modify rows grey out.
SHELL_PAGE_SCRIPT_BODY = """
  import { connectToShell } from "/_static/app_contract.js";
  import { installElementContextMenu } from "/_static/context_menu.js";
  let handshake = null;
  const connection = connectToShell({
    onHandshake: (received) => {
      handshake = received;
      connection.location(location.pathname + location.search, document.title);
    },
  });
  installElementContextMenu({ connection, handshake: () => handshake });
"""
SHELL_PAGE_SCRIPT = f'<script type="module">{SHELL_PAGE_SCRIPT_BODY}</script>'


def inline_script_source(body: str) -> str:
    """The Content-Security-Policy source admitting one inline <script> whose body is exactly ``body``."""
    return "'sha256-" + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() + "'"


# Every HTML page is served under this policy (the app is reachable from the
# internet once the workspace is shared): scripts only from this origin plus the
# inline blocks listed here by hash, fetches, sockets and images only from this
# origin, inline styles, frames of any http(s) page, no plugins. Anything else a
# page pulls in (a CDN script, Google Fonts, an image hosted elsewhere, a
# third-party API called from the browser) is blocked until its origin is added
# to the matching directive; a new inline <script> needs its
# ``inline_script_source`` added.
# The browser posts every block to ``/_csp-report`` below, which logs it on
# stderr (the supervisor log), so a blocked resource is never silent; the
# ``'report-sample'`` makes the browser include where a blocked inline script
# is and how it starts, since the report otherwise names it only as "inline".
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    f"script-src 'self' 'report-sample' {inline_script_source(SHELL_PAGE_SCRIPT_BODY)}; "
    "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-src http: https:; media-src 'self' https://*.vapi.ai https://storage.googleapis.com https://*.amazonaws.com; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; "
    "report-uri /_csp-report"
)
BROWSER_EXTENSION_SCHEMES = ("chrome-extension:", "moz-extension:", "safari-web-extension:")


class HealthResponse(FrozenModel):
    """What the health probe answers."""

    status: str = Field(description="Always 'ok'")


class AppState(FrozenModel):
    """Everything the page shows."""

    calls: list[Call] = Field(description="Every logged call, newest first")
    settings: Settings = Field(description="The AI answerer's setup and the user's details")
    case_stages: dict[str, int] = Field(description="Each company's lawsuit progress, an index into stages")
    stages: list[str] = Field(description="The lawsuit progress steps in order")


class CallInput(FrozenModel):
    """A call to log, or the fields of a call to change."""

    number: str | None = Field(default=None, description="The number on caller ID")
    when: str | None = Field(default=None, description="When the call came in, like 2026-12-03T10:12")
    spam_risk: bool | None = Field(default=None, description="Whether the phone labelled it Spam Risk")
    kind: str | None = Field(default=None, description="What kind of call it was")
    pitch: str | None = Field(default=None, description="What they were selling")
    company: str | None = Field(default=None, description="The company name they gave")
    callback: str | None = Field(default=None, description="The callback number or website they gave")
    notes: str | None = Field(default=None, description="Free-form notes")
    ftc: bool | None = Field(default=None, description="Whether it has been reported to the FTC")
    fcc: bool | None = Field(default=None, description="Whether it has been reported to the FCC")


class SettingsInput(FrozenModel):
    """The settings the user can change."""

    persona: Persona | None = Field(default=None, description="How the AI plays the caller")
    my_number: str | None = Field(default=None, description="The user's own mobile number")
    on_dnc_list: bool | None = Field(default=None, description="Whether the user's number is on the Do Not Call list")
    dnc_since: str | None = Field(default=None, description="When it went on the list, YYYY-MM-DD")


class CaseStageInput(FrozenModel):
    """A lawsuit's new progress."""

    company: str = Field(description="The company the lawsuit is against")
    stage: int = Field(description="Index into the progress steps")


class SetupInput(FrozenModel):
    """Where the AI answerer's new phone number should be."""

    area_code: str = Field(description="The three-digit US area code wanted for the AI's number")


class SyncResult(FrozenModel):
    """What pulling calls from the phone service found."""

    added: int = Field(description="How many calls were added or completed")
    state: AppState = Field(description="Everything the page shows, after the pull")


# What every route exchanges, which the app's API document publishes and every parse and answer
# is checked against (build-app skill, "The app describes its own API"): a route that reads or
# answers JSON names its pydantic models here and uses ``parse_request_body`` and
# ``model_response``; a page, a file or a stream is declared schemaless with the reason.
ROUTE_TABLE: RouteTable = {
    ("GET", "/"): SchemalessRoute(reason="the app's page"),
    ("GET", "/_static/{basename}"): SchemalessRoute(reason="a browser-side module the shell builds"),
    ("GET", "/assets/{basename}"): SchemalessRoute(reason="the page's own script and styles"),
    ("GET", "/health"): RouteModels(response_model=HealthResponse),
    ("POST", "/_csp-report"): SchemalessRoute(reason="the browser's report of what the page's policy blocked"),
    ("GET", "/api/state"): RouteModels(response_model=AppState),
    ("POST", "/api/calls"): RouteModels(request_model=CallInput, response_model=AppState, success_status=201),
    ("PATCH", "/api/calls/{call_id}"): RouteModels(request_model=CallInput, response_model=AppState),
    ("DELETE", "/api/calls/{call_id}"): RouteModels(response_model=AppState),
    ("GET", "/api/calls/{call_id}/raw"): SchemalessRoute(reason="the phone service's untouched record of the call, pretty-printed"),
    ("PUT", "/api/settings"): RouteModels(request_model=SettingsInput, response_model=AppState),
    ("PUT", "/api/cases"): RouteModels(request_model=CaseStageInput, response_model=AppState),
    ("POST", "/api/sync"): RouteModels(response_model=SyncResult),
    ("POST", "/api/setup"): RouteModels(request_model=SetupInput, response_model=AppState),
    ("GET", "/spam-bot.vcf"): SchemalessRoute(reason="a contact card for the AI answerer's number"),
}

STORE = Store(DATA_DIR)


def current_state() -> AppState:
    calls = sorted(STORE.calls(), key=lambda c: c.when, reverse=True)
    return AppState(calls=calls, settings=STORE.settings(), case_stages=STORE.case_stages(), stages=list(CASE_STAGES))

app = Flask("spam_calls", static_folder=None)
# The app describes its own API: an OpenAPI document of every route below, served at the
# manifest's api_schema_path.
register_api_schema_route(
    app, DEFAULT_API_SCHEMA_PATH, title='Spam Call Tracker', description='Log spam calls on your phone, track repeat offenders, build TCPA lawsuit cases, and prepare FTC/FCC reports.', route_table=ROUTE_TABLE
)


@app.after_request
def add_content_security_policy(response: Response) -> Response:
    if response.mimetype == "text/html":
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    return response


@app.route("/")
def index() -> Response:
    """The app's page."""
    page = (ASSETS_DIR / "index.html").read_text()
    return Response(page.replace("<!--SHELL_PAGE_SCRIPT-->", SHELL_PAGE_SCRIPT), mimetype="text/html")


ASSETS_DIR = Path(__file__).parent / "assets"
ASSET_TYPES = {"app.js": "text/javascript", "app.css": "text/css"}


@app.route("/assets/<basename>")
def asset(basename: str) -> Response:
    """The page's own script and stylesheet."""
    if basename not in ASSET_TYPES:
        abort(404)
    return send_file(ASSETS_DIR / basename, mimetype=ASSET_TYPES[basename], max_age=0)


@app.route("/spam-bot.vcf")
def contact_card() -> Response:
    """A contact card for the AI answerer's number, to save in the phone as "Spam Bot"."""
    number = STORE.settings().phone_number
    if not number:
        abort(404)
    card = f"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Spam Bot\r\nN:Bot;Spam;;;\r\nTEL;TYPE=CELL:{number}\r\nEND:VCARD\r\n"
    return Response(card, mimetype="text/vcard", headers={"Content-Disposition": 'attachment; filename="spam-bot.vcf"'})


@app.route("/api/state")
def get_state() -> Response:
    """Everything the page shows: the call log, the AI answerer's setup, and lawsuit progress."""
    return model_response(current_state())


@app.route("/api/calls", methods=["POST"])
def log_call() -> Response:
    """Log a spam call by hand."""
    body = parse_request_body(CallInput)
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if not fields.get("number") or not fields.get("when"):
        return error_response("A call needs a number and a time.", 400)
    with LOCK:
        STORE.save_calls([*STORE.calls(), Call(id=new_call_id(), **fields)])
    return model_response(current_state(), 201)


@app.route("/api/calls/<call_id>", methods=["PATCH"])
def change_call(call_id: str) -> Response:
    """Change a call's details, or mark it reported."""
    body = parse_request_body(CallInput)
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    with LOCK:
        calls = STORE.calls()
        if not any(c.id == call_id for c in calls):
            return error_response("No such call.", 404)
        STORE.save_calls([c.model_copy(update=fields) if c.id == call_id else c for c in calls])
    return model_response(current_state())


@app.route("/api/calls/<call_id>", methods=["DELETE"])
def delete_call(call_id: str) -> Response:
    """Remove a call from the log."""
    with LOCK:
        calls = STORE.calls()
        if not any(c.id == call_id for c in calls):
            return error_response("No such call.", 404)
        STORE.save_calls([c for c in calls if c.id != call_id])
    return model_response(current_state())


@app.route("/api/calls/<call_id>/raw")
def raw_call(call_id: str) -> Response:
    """The phone service's untouched record of a call the AI answered."""
    call = next((c for c in STORE.calls() if c.id == call_id), None)
    record = STORE.raw(call.ai.vapi_call_id) if call and call.ai else None
    if record is None:
        abort(404)
    return Response(json.dumps(record, indent=2), mimetype="application/json")


@app.route("/api/settings", methods=["PUT"])
def change_settings() -> Response:
    """Change the AI answerer's character or the user's own details."""
    body = parse_request_body(SettingsInput)
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if "persona" in fields:
        fields["persona"] = Persona.model_validate(fields["persona"])
    with LOCK:
        STORE.save_settings(STORE.settings().model_copy(update=fields))
    if "persona" in fields:
        try:
            vapi.update_persona(STORE)
        except vapi.VapiError as error:
            return error_response(f"Saved here, but the phone service didn't take the change: {error}", 502)
    return model_response(current_state())


@app.route("/api/cases", methods=["PUT"])
def change_case() -> Response:
    """Move a lawsuit to another step."""
    body = parse_request_body(CaseStageInput)
    if not 0 <= body.stage < len(CASE_STAGES):
        return error_response("No such step.", 400)
    with LOCK:
        stages = STORE.case_stages()
        stages[body.company] = body.stage
        STORE.save_case_stages(stages)
    return model_response(current_state())


@app.route("/api/setup", methods=["POST"])
def set_up_line() -> Response:
    """Create the AI answerer and give it a phone number, using the connected Vapi account."""
    body = parse_request_body(SetupInput)
    area_code = "".join(ch for ch in body.area_code if ch.isdigit())
    if len(area_code) != 3:
        return error_response("Enter a three-digit area code.", 400)
    try:
        with LOCK:
            vapi.set_up(STORE, area_code)
    except vapi.VapiError as error:
        return error_response(f"Couldn't set up the line: {error}", 502)
    except FileNotFoundError:
        return error_response("Connect a Vapi account to this workspace first.", 502)
    return model_response(current_state())


@app.route("/api/sync", methods=["POST"])
def sync_calls() -> Response:
    """Pull in every call the AI answerer has finished."""
    try:
        with LOCK:
            added = vapi.sync(STORE)
    except vapi.VapiError as error:
        return error_response(f"Couldn't reach the phone service: {error}", 502)
    return model_response(SyncResult(added=added, state=current_state()))


@app.route("/_csp-report", methods=["POST"])
def content_security_policy_report() -> Response:
    """Where the browser reports what the page's security policy blocked."""
    body = request.get_json(force=True, silent=True)
    report = body.get("csp-report") if isinstance(body, dict) else None
    if not isinstance(report, dict):
        return Response(status=204)
    blocked, page, source, directive, line, sample = (
        str(report.get(key, ""))[:500]
        for key in ("blocked-uri", "document-uri", "source-file", "effective-directive", "line-number", "script-sample")
    )
    # A block caused by a browser extension is the policy doing its job and is not logged.
    if blocked.startswith(BROWSER_EXTENSION_SCHEMES) or source.startswith(BROWSER_EXTENSION_SCHEMES):
        return Response(status=204)
    # An inline script or style is reported as "inline": say where it is and how it starts instead.
    where = f" at {source}:{line}" if source and line else ""
    starting = f" starting {sample!r}" if sample else ""
    remedy = (
        "add its inline_script_source to CONTENT_SECURITY_POLICY if the page needs it"
        if blocked == "inline"
        else "add its origin to CONTENT_SECURITY_POLICY if the page needs it"
    )
    logger.error(
        "Content-Security-Policy blocked {!r} on {!r} ({}){}{}; {}", blocked, page, directive, where, starting, remedy
    )
    return Response(status=204)


@app.route("/_static/<basename>")
def shell_module(basename: str) -> Response:
    """One of the two browser-side modules the workspace shell builds and every app serves from its own origin."""
    # The two shell-built modules and nothing else: a name that is not one of
    # them is a 404, so this route can never read outside that directory.
    if basename not in SHELL_STATIC_MODULE_NAMES:
        abort(404)
    module_path = SHELL_STATIC_MODULES_DIR / basename
    if not module_path.is_file():
        abort(404)
    # Flask resolves a relative path against the app's own directory, not the cwd.
    return send_file(module_path.absolute(), mimetype="text/javascript")


@app.route("/health")
def health() -> Response:
    """Whether the app is up."""
    return model_response(HealthResponse(status="ok"))


def main() -> None:
    setup_logging()
    run_simple(
        "127.0.0.1", PORT, app, threaded=True, use_reloader=False, use_debugger=False
    )


if __name__ == "__main__":
    main()
