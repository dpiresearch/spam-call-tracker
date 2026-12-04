"""The app's saved data: the call log, the AI answerer's settings, and each lawsuit's progress.

Everything lives as JSON under the data directory the runner passes in. Each call the AI
answered also keeps its untouched phone-service record under ``raw/`` so a later change in
how calls are read never needs the service again.
"""

import json
import threading
import uuid
from pathlib import Path
from typing import Any

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

LOCK = threading.Lock()

CASE_STAGES = ("Logging calls", "Ready for letter", "Letter sent", "Small claims filed", "Settled")


class AiDetails(FrozenModel):
    """What the AI answerer brought back from a call."""

    vapi_call_id: str = Field(description="The phone service's id for the call")
    minutes: float = Field(description="How long the AI kept the caller on the line")
    agent: str = Field(default="", description="The caller's name as they gave it")
    address: str = Field(default="", description="The company's mailing address as the caller gave it")
    website: str = Field(default="", description="The company's website as the caller gave it")
    in_us: str = Field(default="", description="Where the caller said they were calling from")
    summary: str = Field(default="", description="A short summary of the call")
    recording_url: str = Field(default="", description="Where the call's recording can be played")
    transcript: list[tuple[str, str]] = Field(default_factory=list, description="Who said what: (speaker, words), speaker 'AI' or 'Caller'")
    analyzed: bool = Field(default=False, description="Whether the phone service had finished reading the call when it was saved")


class Call(FrozenModel):
    """One spam call in the log."""

    id: str = Field(description="The call's id in this app")
    number: str = Field(default="", description="The number on caller ID")
    when: str = Field(description="When the call came in, ISO 8601 local time like 2026-12-03T10:12")
    spam_risk: bool = Field(default=True, description="Whether the phone labelled it Spam Risk")
    kind: str = Field(default="Recorded voice / robocall", description="What kind of call it was")
    pitch: str = Field(default="", description="What they were selling")
    company: str = Field(default="", description="The company name they gave")
    callback: str = Field(default="", description="The callback number or website they gave")
    notes: str = Field(default="", description="Free-form notes")
    ftc: bool = Field(default=False, description="Whether it has been reported to the FTC")
    fcc: bool = Field(default=False, description="Whether it has been reported to the FCC")
    ai: AiDetails | None = Field(default=None, description="What the AI answerer brought back, when it took the call")


class Persona(FrozenModel):
    """How the AI answerer plays the caller."""

    character_name: str = Field(default="Doris", description="The character's first name")
    character: str = Field(default="Doris, 74, retired, chatty, a little hard of hearing, lives alone with her cat", description="Who the AI pretends to be")
    voice: str = Field(default="Leah", description="The voice it speaks in")
    fake_details: str = Field(
        default='Name: Doris Kettleman\nCar: 2014 Buick LaCrosse, 88,000 miles\nCard: "it\'s in my other purse, hold on..."',
        description="Made-up details it may give",
    )
    first_message: str = Field(default="Hello? Oh, hello dear. Just so you know, this call may be recorded. Who's calling?", description="The first thing it says")


class Settings(FrozenModel):
    """The AI answerer's setup and the user's own details."""

    persona: Persona = Field(default_factory=Persona, description="How the AI plays the caller")
    assistant_id: str = Field(default="", description="The phone service's id for the AI answerer")
    phone_number_id: str = Field(default="", description="The phone service's id for the AI's number")
    phone_number: str = Field(default="", description="The AI answerer's phone number")
    my_number: str = Field(default="", description="The user's own mobile number, so calls they merge in aren't logged as from them")
    on_dnc_list: bool = Field(default=True, description="Whether the user's number is on the Do Not Call list")
    dnc_since: str = Field(default="", description="When the user's number went on the Do Not Call list, YYYY-MM-DD")
    last_sync: str = Field(default="", description="When calls were last pulled from the phone service")


class Store:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir

    def _read(self, name: str, default: Any) -> Any:
        path = self.data_dir / name
        if not path.exists():
            return default
        return json.loads(path.read_text())

    def _write(self, name: str, value: Any) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self.data_dir / name
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(value, indent=2))
        tmp.replace(path)

    def calls(self) -> list[Call]:
        return [Call.model_validate(c) for c in self._read("calls.json", [])]

    def save_calls(self, calls: list[Call]) -> None:
        self._write("calls.json", [c.model_dump() for c in calls])

    def settings(self) -> Settings:
        return Settings.model_validate(self._read("settings.json", {}))

    def save_settings(self, settings: Settings) -> None:
        self._write("settings.json", settings.model_dump())

    def case_stages(self) -> dict[str, int]:
        return self._read("cases.json", {})

    def save_case_stages(self, stages: dict[str, int]) -> None:
        self._write("cases.json", stages)

    def save_raw(self, vapi_call_id: str, record: dict) -> None:
        raw_dir = self.data_dir / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        (raw_dir / f"{vapi_call_id}.json").write_text(json.dumps(record, indent=2))

    def raw(self, vapi_call_id: str) -> dict | None:
        path = self.data_dir / "raw" / f"{Path(vapi_call_id).name}.json"
        return json.loads(path.read_text()) if path.exists() else None


def new_call_id() -> str:
    return "c-" + uuid.uuid4().hex[:10]
