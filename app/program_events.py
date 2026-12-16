"""Archive events emitted by the ESP32, including while this server was offline."""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from threading import Lock

from fastapi import APIRouter, HTTPException

from .files_api import read_file
from .settings import PROGRAM_EVENTS_FILE
from .storage import store


class ProgramEventStore:
    def __init__(self, path=PROGRAM_EVENTS_FILE, max_entries=5000):
        self.path = Path(path)
        self.max_entries = max_entries
        self.lock = Lock()

    def _load(self):
        if not self.path.exists():
            return {}
        # Do not silently overwrite a damaged archive.
        return json.loads(self.path.read_text(encoding="utf-8"))

    def get(self, name):
        with self.lock:
            return deepcopy(self._load().get(name, {"events": []}))

    def merge(self, name, payload):
        stream = payload["stream"]
        incoming = payload["events"]
        if not isinstance(stream, str) or not isinstance(incoming, list):
            raise ValueError("invalid_event_log")
        # Validate before updating the archive or its cursor.
        if any(not isinstance(event, dict) or type(event.get("id")) is not int
               or event["id"] < 1 for event in incoming):
            raise ValueError("invalid_event_log")
        incoming = sorted(incoming, key=lambda event: event["id"])
        with self.lock:
            data = self._load()
            device = data.setdefault(name, {"events": [], "missing_events": 0})
            cursor = device.get("last_id", 0) if device.get("stream") == stream else 0
            for event in incoming:
                if event["id"] <= cursor:
                    continue
                device["missing_events"] = device.get("missing_events", 0) + event["id"] - cursor - 1
                device["events"].append({**event, "stream": stream})
                cursor = event["id"]
            if (device.get("stream") == stream and device.get("last_id") == cursor
                    and device.get("source_error") == payload.get("error")):
                return deepcopy(device)
            device.update({
                "stream": stream, "last_id": cursor,
                "last_updated_at": datetime.now(timezone.utc).isoformat(),
                "source_error": payload.get("error"),
                "events": device["events"][-self.max_entries:],
            })
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_name(self.path.name + ".tmp")
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, self.path)
            return deepcopy(device)


event_store = ProgramEventStore()
router = APIRouter()


async def sync_program_events(device):
    # Reuse maintenance's authenticated, checksum-verified file download.
    response = await read_file(device["name"], "program_events.json")
    return event_store.merge(device["name"], json.loads(response["content"]))


async def poll_program_events():
    while True:
        for device in store.list_devices():
            if not device.get("enabled", True):
                continue
            try:
                await sync_program_events(device)
            except Exception as exc:
                # Devices without the new firmware can keep serving irrigation.
                print("Program event sync failed for {}: {}".format(device["name"], exc))
        await asyncio.sleep(60)


@router.get("/devices/{name}/program-events")
async def program_events(name: str, sync: bool = True):
    device = store.get_device(name)
    if not device:
        raise HTTPException(status_code=404, detail="device_not_found")
    sync_error = None
    if sync and device.get("enabled", True):
        try:
            archive = await sync_program_events(device)
        except Exception as exc:
            sync_error = str(exc)
            archive = event_store.get(name)
    else:
        archive = event_store.get(name)
    return {"ok": True, "device": name, "sync_error": sync_error, **archive}
