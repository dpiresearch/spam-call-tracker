"""Talking to the phone service (Vapi) that runs the AI answerer.

Requests go through the workspace's connection tool, which attaches the user's key; the key
never passes through this app.
"""

import json
import subprocess
from datetime import datetime
from typing import Any

from loguru import logger

from spam_calls.store import AiDetails, Call, Settings, Store, new_call_id
from spam_calls.vapi_assistant import build_assistant

API = "https://api.vapi.ai"


class VapiError(Exception):
    pass


def request(method: str, path: str, body: dict | None = None) -> Any:
    args = ["latchkey", "curl", "-s", "-X", method, API + path, "-w", "\n%{http_code}"]
    if body is not None:
        args += ["-H", "Content-Type: application/json", "--data-binary", json.dumps(body)]
    result = subprocess.run(args, capture_output=True, text=True, timeout=60)
    text, _, status = result.stdout.rpartition("\n")
    if result.returncode != 0 or not status.isdigit() or int(status) >= 400:
        logger.error("Vapi {} {} failed ({}): {} {}", method, path, status, text[:500], result.stderr[:300])
        raise VapiError(f"The phone service refused the request ({status or 'no answer'}): {text[:300]}")
    return json.loads(text) if text.strip() else None


def digits(number: str) -> str:
    return "".join(ch for ch in number if ch.isdigit())[-10:]


def pretty_number(number: str) -> str:
    d = digits(number)
    return f"({d[:3]}) {d[3:6]}-{d[6:]}" if len(d) == 10 else number


def set_up(store: Store, area_code: str) -> Settings:
    """Create the AI answerer and its phone number, or update them when they already exist."""
    settings = store.settings()
    body = build_assistant(settings.persona.model_dump())
    if settings.assistant_id:
        request("PATCH", f"/assistant/{settings.assistant_id}", body)
        assistant_id = settings.assistant_id
    else:
        assistant_id = str(request("POST", "/assistant", body)["id"])
    settings = settings.model_copy(update={"assistant_id": assistant_id})
    store.save_settings(settings)
    if not settings.phone_number_id:
        payload: dict = {"provider": "vapi", "name": "Spam Call Answerer", "assistantId": assistant_id}
        if area_code:
            payload["numberDesiredAreaCode"] = area_code
        created = request("POST", "/phone-number", payload)
        settings = settings.model_copy(update={"phone_number_id": str(created["id"]), "phone_number": str(created.get("number") or "")})
        store.save_settings(settings)
    if not settings.phone_number:
        found = request("GET", f"/phone-number/{settings.phone_number_id}")
        settings = settings.model_copy(update={"phone_number": str(found.get("number") or "")})
        store.save_settings(settings)
    return settings


def update_persona(store: Store) -> None:
    settings = store.settings()
    if settings.assistant_id:
        request("PATCH", f"/assistant/{settings.assistant_id}", build_assistant(settings.persona.model_dump()))


def _local_iso(stamp: str) -> str:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%dT%H:%M")


def _transcript(record: dict) -> list[tuple[str, str]]:
    messages = record.get("messages") or (record.get("artifact") or {}).get("messages") or []
    lines: list[tuple[str, str]] = []
    for m in messages:
        role = m.get("role")
        words = (m.get("message") or "").strip()
        if role in ("bot", "assistant") and words:
            lines.append(("AI", words))
        elif role == "user" and words:
            lines.append(("Caller", words))
    return lines


def _ai_details(record: dict) -> AiDetails:
    analysis = record.get("analysis") or {}
    data = analysis.get("structuredData") or {}
    started, ended = record.get("startedAt"), record.get("endedAt")
    minutes = 0.0
    if started and ended:
        minutes = (datetime.fromisoformat(ended.replace("Z", "+00:00")) - datetime.fromisoformat(started.replace("Z", "+00:00"))).total_seconds() / 60
    artifact = record.get("artifact") or {}
    return AiDetails(
        vapi_call_id=str(record["id"]),
        minutes=round(minutes, 1),
        agent=str(data.get("agent") or ""),
        address=str(data.get("address") or ""),
        website=str(data.get("website") or ""),
        in_us=str(data.get("in_us") or ""),
        summary=str(analysis.get("summary") or ""),
        recording_url=str(record.get("recordingUrl") or artifact.get("recordingUrl") or ""),
        transcript=_transcript(record),
        analyzed=bool(analysis),
    )


def sync(store: Store) -> int:
    """Pull every finished call the AI answered into the log. Returns how many calls were added or completed."""
    settings = store.settings()
    if not settings.assistant_id:
        return 0
    records = request("GET", f"/call?assistantId={settings.assistant_id}&limit=100")
    calls = store.calls()
    by_vapi = {c.ai.vapi_call_id: i for i, c in enumerate(calls) if c.ai}
    changed = 0
    for record in records:
        if record.get("status") != "ended" or not record.get("startedAt"):
            continue
        vapi_id = str(record["id"])
        existing = by_vapi.get(vapi_id)
        old_ai = calls[existing].ai if existing is not None else None
        if old_ai is not None and old_ai.analyzed:
            continue
        store.save_raw(vapi_id, record)
        ai = _ai_details(record)
        data = (record.get("analysis") or {}).get("structuredData") or {}
        caller = str((record.get("customer") or {}).get("number") or "")
        if settings.my_number and digits(caller) == digits(settings.my_number):
            caller = ""
        found = {
            "company": str(data.get("company") or ""),
            "pitch": str(data.get("pitch") or ""),
            "callback": ", ".join(v for v in (str(data.get("callback") or ""), ai.website) if v),
        }
        if existing is None:
            calls.append(
                Call(
                    id=new_call_id(),
                    number=pretty_number(caller) if caller else "",
                    when=_local_iso(record["startedAt"]),
                    kind="Recorded voice / robocall" if data.get("robocall") else "Live person",
                    ai=ai,
                    **found,
                )
            )
        else:
            old = calls[existing]
            fill = {k: v for k, v in found.items() if v and not getattr(old, k)}
            calls[existing] = old.model_copy(update={"ai": ai, **fill})
        changed += 1
    store.save_calls(calls)
    store.save_settings(store.settings().model_copy(update={"last_sync": datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M")}))
    return changed
