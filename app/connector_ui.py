"""What Deban's own window can do about connected apps. These are addresses of the
window's service, so each needs the window's token (see access.py); a connected
app has no way to call them."""
from fastapi import HTTPException

from .connector import connector


def _done(ok: bool):
    if not ok:
        raise HTTPException(409, "No longer waiting")
    return {"ok": True}


def begun_in_window():
    """The person began a meeting in Deban's own window, also in one Deban had put
    up for the plugin: it is theirs from here on, not left and not quit."""
    if connector.lifecycle.for_plugin:
        connector.lifecycle.person_opened()
        connector._tell("theirs")


def add_routes(app):
    """Added one by one, not as a router, so that each appears in app.routes, where
    the test that every address refuses a request without the token looks."""

    @app.get("/api/connector/state")
    def state():
        return connector.window_state()

    @app.post("/api/connector/pair/{pair_id}/approve")
    def approve_pair(pair_id: str):
        return _done(connector.approve_pair(pair_id))

    @app.post("/api/connector/pair/{pair_id}/deny")
    def deny_pair(pair_id: str):
        return _done(connector.deny_pair(pair_id))

    @app.post("/api/connector/start/{request_id}/confirm")
    def confirm_start(request_id: str):
        return _done(connector.confirm_start(request_id))

    @app.post("/api/connector/start/{request_id}/hold")
    def hold_start(request_id: str):
        return _done(connector.hold_start(request_id))

    @app.post("/api/connector/start/{request_id}/cancel")
    def cancel_start(request_id: str):
        return _done(connector.cancel_start(request_id))

    @app.post("/api/connector/window-closed")
    def window_closed():
        connector.window_closed()
        return {"ok": True}

    @app.post("/api/connector/still-there")
    def still_there():
        return _done(connector.lifecycle.still_there())

    @app.post("/api/connector/notice-seen")
    def notice_seen():
        return _done(connector.notice_seen())

    @app.post("/api/connector/end")
    def end_from_card():
        return _done(connector.end_from_card())

    @app.post("/api/connector/away-seen")
    def away_seen():
        return _done(connector.lifecycle.away_seen())

    @app.post("/api/connector/disconnect")
    def disconnect():
        return _done(connector.disconnect())

    @app.post("/api/connector/ask-again")
    def ask_again():
        if not connector.ask_again():
            raise HTTPException(507, "Could not be saved")
        return {"ok": True}
