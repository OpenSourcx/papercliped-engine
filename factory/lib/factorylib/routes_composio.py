"""The board's addresses for Google Drive backups through the Composio CLI on this computer.

No key passes through the board: the CLI keeps the sign-ins. These never remove, log out or replace
an account, and never turn backups on. The one thing they write is the id of the account you chose.
"""

from factorylib import composio
from factorylib.boardaccess import OWNER
from factorylib.boardrequest import Answer, Route
from factorylib.composiocli import AlreadyConnected, ComposioError


def status_of(request, pending=None):
    st = composio.status(request.config)
    saved = st["connected_account_id"]
    # Google's consent just finished for the account this board started:
    # keep that one (it's the one you picked), unless you'd already chosen.
    if pending and not saved and any(a["id"] == pending for a in st["accounts"]):
        version, _warnings = composio.save_account(request.project, pending)
        st = composio.status(request.config)
        st["version"] = version
    st["label"] = {"drive_connected": "Connected", "error": "Failed"}.get(st["state"], st["message"])
    return st


def status(request):
    return status_of(request, request.query.get("pending"))


def refuse(st, wanted):
    say = st["next"]["say"] if st.get("next") else "nothing to do"
    return Answer(409, {"error": f"{st['message']}: {say}", "status": st, "wanted": wanted})


def connect(request):
    """Start Google's consent through `composio link`, only when no Drive account is connected:
    an existing one is reused, never replaced."""
    st = composio.status(request.config)
    if st["state"] != "drive_disconnected":
        return refuse(st, "drive_disconnected")
    try:
        link = composio.start_link()
    except AlreadyConnected as e:
        return Answer(409, {"error": str(e), "status": status_of(request)})
    except ComposioError as e:
        return Answer(400, {"error": f"Composio: {e}"})
    return {"redirect_url": link["redirect_url"], "pending": link.get("connected_account_id")}


def login(request):
    st = composio.status(request.config)
    if st["state"] != "signed_out":
        return refuse(st, "signed_out")
    try:
        return composio.start_login()
    except ComposioError as e:
        return Answer(400, {"error": f"Composio: {e}", "command": "composio login"})


def use(request):
    try:
        version, warnings = composio.choose(request.project, str(request.data.get("id", "")))
    except ComposioError as e:
        return Answer(400, {"error": f"Composio: {e}"})
    return {"version": version, "warnings": warnings, "status": status_of(request)}


ROUTES = [
    Route("GET", "/api/composio/status", OWNER, status),
    Route("POST", "/api/composio/connect", OWNER, connect),
    Route("POST", "/api/composio/login", OWNER, login),
    Route("POST", "/api/composio/use", OWNER, use),
]
