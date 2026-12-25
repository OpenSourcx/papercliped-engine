"""The board's address for the page of skills and words."""

from factorylib.boardaccess import VIEWER
from factorylib.boardrequest import Answer, Route
from factorylib.skilllibrary import library


def show(request):
    wanted, projects = request.query.get("project"), request.board.projects()
    project = next((p for p in projects if p["name"] == wanted), None) if wanted else projects[0] if projects else None
    if project is None:
        return Answer(404, {"error": "no such project on the board"})
    return {"project": project["name"], "projects": [p["name"] for p in projects], **library(project["path"])}


ROUTES = [Route("GET", "/api/library", VIEWER, show)]
