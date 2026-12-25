"""The board's addresses for jobs: what the page and the graph read, and answering a job."""

from factorylib import boardviews
from factorylib.boardaccess import ANSWERS, VIEWER
from factorylib.boardrequest import Answer, Route
from factorylib.githubchecks import github_job_checks
from factorylib.jobactions import ActionError, run_action


def session(request):
    return request.door.session(request)


def act(request):
    return run_action(request.board, request.data, request.viewer)


def checks(request):
    try:
        return github_job_checks(request.board, request.query.get("project", ""), request.query.get("job", ""))
    except ActionError as e:
        return Answer(404, {"error": str(e)})


def progress(request):
    return Answer(*boardviews.progress_view(request.board, request.query.get("project", ""), request.query.get("job", "")))


def conflict(request):
    return Answer(*boardviews.conflict_preview(request.board, request.query.get("project", ""),
                                               request.query.get("job", ""), request.query.get("head", "")))


def graph(request):
    return Answer(*boardviews.graph_data(request.board, request.query.get("project") or None))


def group(request):
    return Answer(*boardviews.group_data(request.board, request.query.get("project"), request.query.get("group"),
                                         request.viewer, request.door.can_answer(request)))


def runner(request):
    return {"jobs": request.board.runner_states(public=request.door.phone), "on": request.board.runner_on,
            "available": True}


ROUTES = [
    Route("GET", "/api/session", VIEWER, session),
    Route("POST", "/api/act", ANSWERS, act, limit=100_000),
    Route("GET", "/api/github-checks", VIEWER, checks),
    Route("GET", "/api/progress", VIEWER, progress),
    Route("GET", "/api/conflict", VIEWER, conflict),
    Route("GET", "/api/graph", VIEWER, graph),
    Route("GET", "/api/group", VIEWER, group),
    Route("GET", "/api/runner", VIEWER, runner),
]
