"""The board's addresses for signing in with GitHub, from a phone or another device."""

from factorylib import githubsignin
from factorylib.boardaccess import SIGNIN
from factorylib.boardrequest import Answer, Route


def person(request):
    return request.viewer["login"].lower()


def begin(request):
    return githubsignin.start(person(request))


def check(request):
    said = githubsignin.check(person(request), str(request.data.get("id", "")), request.headers.get("User-Agent") or "")
    cookie = said.pop("cookie", None)
    return Answer(200, said, [githubsignin.set_cookie(cookie)] if cookie else [])


def leave(request):
    githubsignin.sign_out(request.headers.get("Cookie"))
    return Answer(200, {"ok": True}, [githubsignin.set_cookie("")])


ROUTES = [
    Route("POST", "/api/signin", SIGNIN, begin, limit=1000),
    Route("POST", "/api/signin/check", SIGNIN, check, limit=1000),
    Route("POST", "/api/signout", SIGNIN, leave, limit=1000),
]
