"""The real local server and pipeline with speech recognition and the AI stubbed,
for notices_e2e.mjs and reload_e2e.mjs. MC_DATA_DIR must be an empty temporary
directory; UI_LANG chooses the interface language; E2E_DESKTOP makes it the
desktop app's service, which records by itself. The /__test addresses steer what
happens.
"""
import datetime
import json
import os
import pathlib
import sqlite3
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

data = pathlib.Path(os.environ["MC_DATA_DIR"])
if data.exists() and any(data.iterdir()):
    sys.exit("MC_DATA_DIR must be empty")
data.mkdir(parents=True, exist_ok=True)

import httpx
import numpy as np
import uvicorn
from fastapi.routing import APIRoute

from app import config, consent, db
from app.events import bus
from app.llm import _connection
from app.server import app, pipeline

config.update({"ui_lang": os.environ.get("UI_LANG", "zh"), "src_lang": "ja", "out_lang": "zh", "my_names": ["デバン"],
               "translate_default": False, "desktop_onboarded": True})
consent.set_recording_notice(False)
consent.set_voiceprint(False)

# Invented sample content. These are not real model outputs.
modes = {"alert": "good", "stances": "good", "summary": "good", "check": "good"}


def provider(request):
    body = json.loads(request.content)
    system, user = body["messages"][0]["content"], body["messages"][-1]["content"]
    if user == "Connection test." and modes["check"] != "good":
        return httpx.Response(500, json={"error": "down"})
    if "=== Triggering utterance ===" in user:
        kind = "alert"
        content = {"type": "RESPOND", "confidence": 0.95, "question": "資料の確認はいつできるか", "why": "名前を呼ばれた",
                   "stance": "neutral", "reply_guide": "確認して答える", "reply_src": "確認して、すぐご連絡します。",
                   "reply_kind": "opinion"}
    elif "=== Transcript ===" in user:
        kind = "summary"
        content = {"summary": [{"text": "資料の締め切りは金曜日", "uid": 1}], "decisions": [], "todos": []}
    elif '"positive"' in system:
        kind = "stances"
        content = {k: {"guide": "g", "src": "はい、確認します。"} for k in ("positive", "negative")}
    else:
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
    mode = modes[kind]
    if mode == "timeout":
        time.sleep(1)
        raise httpx.ReadTimeout("slow")
    if mode == "refused":
        return httpx.Response(400, json={"error": "context too long"})
    text = json.dumps(content, ensure_ascii=False)
    if mode == "length":  # thinking used up the room: no answer, asked plainly or asked to think less
        if body.get("stream"):
            chunk = "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "length"}]}) + "\n\ndata: [DONE]\n\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=chunk.encode())
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}, "finish_reason": "length"}]})
    if body.get("stream"):
        chunk = "data: " + json.dumps({"choices": [{"delta": {"content": text}}]}) + "\n\ndata: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=chunk.encode())
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


# A server of the user's own, so that the "think less" switch exists.
pipeline.llm._client = httpx.Client(transport=httpx.MockTransport(provider))
pipeline.llm.connection = _connection({"provider": "compatible", "model": "example-model", "base_url": "http://127.0.0.1:9/v1"})
pipeline.llm._valid = True
pipeline.ready = True
pipeline.asr.engine = object()
pipeline.SAVE_AGAIN_SEC = 0.3
pipeline.SAVE_BEFORE_SUMMARY_SEC = 0.5
for worker in (pipeline._asr_worker, pipeline._engine_worker):
    threading.Thread(target=worker, daemon=True).start()


def mode(kind: str, value: str):
    modes[kind] = value
    return {}


def say():
    """One remote speaker says three lines, ending with the user's name."""
    for line in ("今週の進捗を共有します。", "新しい資料は金曜日が締め切りです。", "デバンさん、資料の確認はいつできますか。"):
        pipeline.asr.transcribe = lambda audio, language=None, line=line: (line, "ja")
        pipeline._process_segment(pipeline.meeting_id, "sys", datetime.datetime.now(), np.zeros(16000 * 4, dtype="float32"))
    return {}


def age(seconds: float):
    """As if the meeting had been recording for this much longer."""
    pipeline.meeting_started -= seconds
    pipeline.sound.before += seconds
    pipeline._pub_state()
    return {}


def sound(channel: str = "sys", level: float = 0.1):
    pipeline.receive_native_audio(pipeline.meeting_id, channel, np.full(1600, level, dtype=np.float32))
    return {}


def microphone(problem: str = ""):
    pipeline.mic_since = time.monotonic()  # no desktop capture here to deliver frames
    pipeline.check_mic(pipeline.meeting_id, problem or None)
    return {}


def old_alert():
    """An alert saved before failures were recorded: only one attitude, long ago."""
    mid = db.insert("meetings", {"title": "old meeting", "started_at": time.time() + 60, "created_at": time.time(), "status": "done"})
    db.insert("interventions", {"meeting_id": mid, "type": "RESPOND", "stance": "neutral", "created_at": time.time() - 86400,
                                "question": "古い質問", "replies": json.dumps({"neutral": {"src": "確認します。"}})})
    return {}


refusing = {"lines": False}
insert = db.insert


def insert_unless_refused(table, row):
    if table == "utterances" and refusing["lines"]:
        raise sqlite3.OperationalError("database or disk is full")
    return insert(table, row)


db.insert = insert_unless_refused


def refuse(on: int = 1):
    """The database takes no lines, or takes them again."""
    refusing["lines"] = bool(on)
    return {}


execute = db.execute
breaking = {"archive": False}


def execute_unless_broken(sql, params=()):
    done = "status='done'" in sql or (sql.startswith("UPDATE meetings SET status=?") and params[:1] == ("done",))
    if breaking["archive"] and done:
        raise sqlite3.OperationalError("database or disk is full")
    return execute(sql, params)


db.execute = execute_unless_broken


def break_archive(on: int = 1):
    """An ended meeting cannot be written as done."""
    breaking["archive"] = bool(on)
    return {}


def quit_app():
    """What the desktop app's quit starts. This server stays up to be looked at."""
    threading.Thread(target=pipeline.shutdown, daemon=True).start()
    return {}


def hurried():
    return {"hurried": pipeline.hurried.is_set()}


def unchecked():
    """The connection is not in use: its last check failed."""
    pipeline.llm._valid, pipeline.llm.check_error = False, "timeout"
    pipeline._pub_state()
    return {}


def event(kind: str, uid: int = 0):
    """An event on its own, for what the window does when nothing follows it."""
    extra = {"kind": "RESPOND", "by": "A", "question": "q", "question_src": "q", "lane": "name",
             "created_at": time.time()} if kind == "intervention_pre" else {"reason": "none"}
    bus.publish({"type": kind, "uid": uid, **extra}, store=False)
    return {}


if os.environ.get("E2E_DESKTOP"):
    app.router.routes.insert(0, APIRoute("/api/desktop/onboarding", lambda: {"completed": True}, methods=["GET"]))

for name, call in (("unchecked", unchecked), ("event", event), ("break_archive", break_archive), ("refuse", refuse), ("quit", quit_app), ("hurried", hurried), ("mode", mode), ("say", say), ("age", age), ("sound", sound), ("microphone", microphone), ("old_alert", old_alert)):
    app.router.routes.insert(0, APIRoute(f"/__test/{name}", call, methods=["GET"]))

from app import access

for name in ("E2E_CODE_SCRIPT", "E2E_CODE_BROWSER"):
    access.add_code(os.environ[name])

uvicorn.run(app, host="127.0.0.1", port=config.get("port"), log_level="warning", access_log=False,
            timeout_graceful_shutdown=1)
