"""Maintainer approval of an exact PR head, then Factory's merge, against a fake GitHub.

Run: python3 -m unittest discover -s factory/tests -v

Each test builds a throwaway project with a bare git origin and puts
factory/tests/fake_gh.py first on PATH as `gh`, so nothing here reaches GitHub,
runs a model or touches this checkout's factory/jobs.
"""

import json
import os
import pty
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent  # this checkout's factory/
JOB_ID = "001-fix-thing"
BRANCH = f"factory/{JOB_ID}"
REPO = "OpenSourcx/papercliped-engine-test"
AGENT_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_SANDBOX",
             "CODEX_SANDBOX_NETWORK_DISABLED", "CODEX_THREAD_ID")


def green(name="ci"):
    return {"name": name, "status": "completed", "conclusion": "success", "html_url": f"https://ci/{name}"}


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="approved-merge-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.origin = self.tmp / "origin.git"
        self.proj = self.tmp / "proj"
        self.ghdir = self.tmp / "gh"
        fakebin = self.tmp / "bin"
        for d in (self.ghdir, fakebin, self.tmp / "home", self.tmp / "claude"):
            d.mkdir()
        (fakebin / "gh").write_text(f"#!/bin/sh\nexec {sys.executable} {HERE / 'fake_gh.py'} \"$@\"\n")
        (fakebin / "gh").chmod(0o755)
        gitconfig = self.tmp / "gitconfig"
        gitconfig.write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n[init]\n\tdefaultBranch = main\n")
        env = {k: v for k, v in os.environ.items() if k not in AGENT_ENV and not k.startswith("FACTORY_")}
        env.update(PATH=f"{fakebin}{os.pathsep}{os.environ['PATH']}", FAKE_GH_DIR=str(self.ghdir),
                   GIT_CONFIG_GLOBAL=str(gitconfig), GIT_CONFIG_NOSYSTEM="1",
                   FACTORY_HOME=str(self.tmp / "home"), CLAUDE_CONFIG_DIR=str(self.tmp / "claude"),
                   FAKE_GATE_RC=str(self.tmp / "gate_rc"))
        self.env = env

        self.git(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.proj.mkdir()
        self.git(self.proj, "init", "-q", "-b", "main")
        shutil.copytree(SRC, self.proj / "factory", ignore=shutil.ignore_patterns("tests", "jobs", "__pycache__"))
        cfg = json.loads((self.proj / "factory" / "config.json").read_text())
        cfg["memory"]["enabled"] = False
        (self.proj / "factory" / "config.json").write_text(json.dumps(cfg, indent=2))
        (self.proj / "factory" / "checks.sh").write_text('#!/usr/bin/env bash\nexit "$(cat "$FAKE_GATE_RC" 2>/dev/null || echo 0)"\n')
        (self.proj / ".gitignore").write_text("factory/jobs/\n.worktrees/\n")
        (self.proj / "src").mkdir()
        (self.proj / "src" / "app.txt").write_text("one\n")
        self.git(self.proj, "add", "-A")
        self.git(self.proj, "commit", "-qm", "base")
        self.git(self.proj, "remote", "add", "origin", str(self.origin))
        self.git(self.proj, "push", "-q", "origin", "main")
        self.git(self.proj, "fetch", "-q", "origin")

        self.wt = self.proj / ".worktrees" / JOB_ID
        self.git(self.proj, "worktree", "add", "-q", "-b", BRANCH, str(self.wt), "origin/main")
        (self.wt / "src" / "app.txt").write_text("one\ntwo\n")
        self.git(self.wt, "commit", "-qam", "fix the thing")
        self.git(self.wt, "push", "-q", "-u", "origin", BRANCH)
        self.state = {"login": "maintainer", "role": "maintain", "repo": REPO, "origin": str(self.origin),
                      "prs": {"85": {"state": "OPEN", "branch": BRANCH, "isDraft": False}},
                      "default_checks": {"runs": [green()], "statuses": []}, "checks": {}}
        self.write_state()

    # ---- helpers ----------------------------------------------------------

    def git(self, cwd, *args):
        res = subprocess.run(["git", *args], cwd=cwd, env=getattr(self, "env", None) or os.environ,
                             capture_output=True, text=True)
        if res.returncode:
            raise AssertionError(f"git {args}: {res.stderr}")
        return res.stdout.strip()

    def write_state(self):
        (self.ghdir / "state.json").write_text(json.dumps(self.state, indent=2))

    def gh_state(self):
        return json.loads((self.ghdir / "state.json").read_text())

    def set_checks(self, sha, runs, statuses=()):
        self.state = self.gh_state()
        self.state["checks"][sha] = {"runs": runs, "statuses": list(statuses)}
        self.write_state()

    def calls(self):
        path = self.ghdir / "calls.jsonl"
        return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []

    def merges(self):
        return self.gh_state().get("merges", [])

    def head(self):
        return self.git(self.tmp, "--git-dir", str(self.origin), "rev-parse", f"refs/heads/{BRANCH}")

    @property
    def jdir(self):
        return self.proj / "factory" / "jobs" / JOB_ID

    def add_job(self, stage, files=None):
        self.jdir.mkdir(parents=True)
        (self.jdir / "round-1").mkdir()
        (self.jdir / "round-1" / "review-code.md").write_text("VERDICT: PASS\n")
        job = {"id": JOB_ID, "issue": 84, "title": "Fix the thing", "issue_url": "https://x/84",
               "pr": 85, "pr_url": "https://x/pull/85", "branch": BRANCH, "worktree": str(self.wt),
               "stage": stage, "round": 1, "round_limit": 3,
               "intake": {"decision": "ACCEPT", "rescoped": False, "risk": "low", "surfaces": [], "size": "s"},
               "agents": {"reviewers": ["code"]}, "gate": "PASS", "reviews": {"code": "PASS"},
               "cost_usd": 0.0, "started": "2026-12-18T00:00:00Z", "ended": None}
        (self.jdir / "job.json").write_text(json.dumps(job, indent=2))
        decision = "APPROVE\nGUARDED: no\n\n## Summary\n- done\n"
        if stage == "needs-human":
            decision = "ESCALATE\nGUARDED: no\n\n## Why\nThe approver escalated every merge.\n"
        (self.jdir / "decision.md").write_text(decision)
        return job

    def read_job(self):
        return json.loads((self.jdir / "job.json").read_text())

    def job(self, *args, input="", env=None):
        return subprocess.run([sys.executable, str(self.proj / "factory" / "bin" / "job"), *args],
                              cwd=self.proj, env={**self.env, **(env or {})}, input=input,
                              capture_output=True, text=True, timeout=120)

    def job_tty(self, *args, lines=(), env=None):
        """`job` with a terminal on stdin, as when a person types it."""
        master, slave = pty.openpty()
        proc = subprocess.Popen([sys.executable, str(self.proj / "factory" / "bin" / "job"), *args],
                                cwd=self.proj, env={**self.env, **(env or {})}, stdin=slave,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        os.close(slave)
        for line in lines:
            os.write(master, (line + "\n").encode())
        try:
            out, err = proc.communicate(timeout=120)
        finally:
            os.close(master)
        return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)

    def approve(self, typed=None, guarded=None):
        lines = [typed or self.head()[:7]] + ([guarded] if guarded is not None else [])
        return self.job_tty("accept", JOB_ID, lines=lines)

    def push_to_pr(self, text):
        """Someone else pushes to the PR's branch on GitHub."""
        other = self.tmp / "other"
        if not other.exists():
            self.git(self.tmp, "clone", "-q", str(self.origin), str(other))
        self.git(other, "fetch", "-q", "origin")
        self.git(other, "checkout", "-q", "-B", BRANCH, f"origin/{BRANCH}")
        (other / "src" / "extra.txt").write_text(text)
        self.git(other, "add", "-A")
        self.git(other, "commit", "-qm", "another change")
        self.git(other, "push", "-q", "origin", BRANCH)

    def move_main(self):
        other = self.tmp / "main-clone"
        self.git(self.tmp, "clone", "-q", str(self.origin), str(other))
        (other / "README.txt").write_text("newer main\n")
        self.git(other, "add", "-A")
        self.git(other, "commit", "-qm", "main moved")
        self.git(other, "push", "-q", "origin", "main")


class AgentApprovalNeverMerges(Fixture):
    def test_approver_agent_approval_goes_to_the_maintainer_not_to_github(self):
        self.add_job("approve")
        res = self.job("merge", JOB_ID)
        self.assertEqual(res.returncode, 0, res.stderr)
        job = self.read_job()
        self.assertEqual(job["stage"], "needs-human")
        self.assertEqual(job["approval_wanted"]["head"], self.head())
        self.assertEqual(job["approval_wanted"]["guarded"], [])
        self.assertEqual(self.merges(), [])
        self.assertFalse(any(c[:2] == ["pr", "merge"] for c in self.calls()))
        self.assertTrue((self.jdir / "decision.md").read_text().startswith("ESCALATE"))
        self.assertIn("## The approver's decision", (self.jdir / "decision.md").read_text())
        self.assertTrue((self.jdir / "approver-decision-1.md").read_text().startswith("APPROVE"))
        comments = [c for c in self.calls() if c[:2] == ["pr", "comment"]]
        self.assertIn(f"approves head {self.head()[:7]}", comments[-1][-1])

    def test_merging_without_a_maintainer_approval_holds(self):
        self.add_job("approve")
        self.assertEqual(self.job("advance", JOB_ID, "merging").returncode, 0)
        res = self.job("merge", JOB_ID)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_job()["stage"], "needs-human")
        self.assertEqual(self.merges(), [])

    def test_an_agent_session_cannot_approve(self):
        self.add_job("needs-human")
        head = self.head()
        for env in ({"CLAUDECODE": "1"}, {"CODEX_SANDBOX": "seatbelt"}, {}):
            res = self.job("accept", JOB_ID, "--head", head, env=env)
            self.assertNotEqual(res.returncode, 0)
            self.assertRegex(res.stderr, "agent can't approve|your own terminal")
        res = self.job_tty("accept", JOB_ID, lines=[head[:7]], env={"CLAUDECODE": "1"})
        self.assertNotEqual(res.returncode, 0)
        self.assertFalse((self.jdir / "approval.json").exists())
        self.assertEqual(self.read_job()["stage"], "needs-human")
        self.assertEqual(self.merges(), [])

    def test_a_forged_board_approval_is_refused(self):
        self.add_job("needs-human")
        res = self.job("accept", JOB_ID, "--head", self.head(), env={"FACTORY_APPROVAL_VIA": "board"})
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("only the factory board", res.stderr)
        self.assertEqual(self.merges(), [])

    def test_a_github_user_without_maintain_cannot_approve(self):
        self.add_job("needs-human")
        self.state["role"] = "write"
        self.write_state()
        res = self.approve()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("has the write role", res.stderr)
        self.assertFalse((self.jdir / "approval.json").exists())
        self.assertEqual(self.merges(), [])

    def test_typing_the_wrong_head_approves_nothing(self):
        self.add_job("needs-human")
        res = self.approve(typed="0000000")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("isn't the PR's head", res.stderr)
        self.assertEqual(self.merges(), [])


class ChecksAfterApproval(Fixture):
    def test_pending_checks_wait_without_another_approval_then_merge_once(self):
        self.add_job("needs-human")
        head = self.head()
        self.set_checks(head, [{"name": "ci", "status": "in_progress", "conclusion": None}])
        res = self.approve()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Waiting for GitHub's checks", res.stdout)
        job = self.read_job()
        self.assertEqual(job["stage"], "merging")
        self.assertEqual(job["merge_wait"]["state"], "checks-pending")
        self.assertIsNone(job.get("approval_wanted"))
        self.assertEqual(self.merges(), [])
        queue = self.job("queue")  # the job holds no concurrency slot while it waits
        self.assertIn("resume", queue.stdout)
        self.assertIn("Waiting for GitHub's checks", queue.stdout)

        self.assertEqual(self.job("merge", JOB_ID).returncode, 0)  # still pending: nothing new
        self.assertEqual(self.merges(), [])
        self.set_checks(head, [green()])
        res = self.job("merge", JOB_ID)  # no terminal, no new approval needed
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_job()["stage"], "merged")
        self.assertEqual([m["sha"] for m in self.merges()], [head])

    def test_required_checks_not_reported_yet_count_as_pending(self):
        self.add_job("needs-human")
        self.state["required"] = ["ci", "deploy-simulation"]
        self.write_state()
        self.assertEqual(self.approve().returncode, 0)
        wait = self.read_job()["merge_wait"]
        self.assertEqual(wait["state"], "checks-pending")
        self.assertIn("deploy-simulation", wait["text"])
        self.assertEqual(self.merges(), [])

    def test_a_failed_check_is_named_instead_of_another_approval_prompt(self):
        self.add_job("needs-human")
        head = self.head()
        detail = "fatal: unable to access 'https://github.com/OpenSourcx/x/': Could not resolve host: github.com"
        self.set_checks(head, [green(), {"name": "deploy-simulation", "status": "completed", "conclusion": "failure",
                                         "html_url": "https://ci/deploy", "output": {"title": detail}}])
        res = self.approve()
        self.assertEqual(res.returncode, 0, res.stderr)
        job = self.read_job()
        self.assertEqual(job["stage"], "needs-human")
        self.assertEqual(job["merge_wait"]["state"], "checks-failed")
        self.assertIn("`deploy-simulation` failure", job["merge_wait"]["text"])
        self.assertIn("Could not resolve host: github.com", job["merge_wait"]["text"])
        self.assertIsNone(job["approval_wanted"])
        comment = [c for c in self.calls() if c[:2] == ["pr", "comment"]][-1][-1]
        self.assertIn("deploy-simulation", comment)
        self.assertNotIn("approves head", comment)
        self.assertIn("deploy-simulation", self.job("queue").stdout)
        self.assertEqual(self.merges(), [])
        self.assertTrue((self.jdir / "approval.json").exists())  # the approval of this head stands

        self.set_checks(head, [green(), green("deploy-simulation")])  # re-run on GitHub, now green
        res = self.job("merge", JOB_ID)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_job()["stage"], "merged")
        self.assertEqual([m["sha"] for m in self.merges()], [head])

    def test_feedback_after_a_failed_check_retires_the_approval(self):
        self.add_job("needs-human")
        self.set_checks(self.head(), [{"name": "ci", "status": "completed", "conclusion": "failure"}])
        self.assertEqual(self.approve().returncode, 0)
        res = self.job("feedback", JOB_ID, input="Fix the failing test.")
        self.assertEqual(res.returncode, 0, res.stderr)
        job = self.read_job()
        self.assertEqual(job["stage"], "build")
        self.assertIsNone(job["merge_wait"])
        self.assertFalse((self.jdir / "approval.json").exists())
        self.assertTrue((self.jdir / "approval-retired-1.json").exists())


class HeadChanges(Fixture):
    def test_a_push_after_approval_needs_a_fresh_approval(self):
        self.add_job("needs-human")
        approved = self.head()
        self.set_checks(approved, [{"name": "ci", "status": "queued", "conclusion": None}])
        self.assertEqual(self.approve().returncode, 0)
        self.push_to_pr("pushed after the approval\n")
        new = self.head()
        self.assertNotEqual(new, approved)
        res = self.job("merge", JOB_ID)
        self.assertEqual(res.returncode, 0, res.stderr)
        job = self.read_job()
        self.assertEqual(job["stage"], "needs-human")
        self.assertEqual(job["approval_wanted"]["head"], new)
        self.assertIn(f"{approved[:7]} was approved, the head is now {new[:7]}",
                      (self.jdir / "decision.md").read_text())
        self.assertFalse((self.jdir / "approval.json").exists())
        retired = json.loads((self.jdir / "approval-retired-1.json").read_text())
        self.assertEqual(retired["head"], approved)
        self.assertEqual(self.merges(), [])

        res = self.job_tty("accept", JOB_ID, "--head", approved, lines=[approved[:7]])
        self.assertNotEqual(res.returncode, 0)  # the old head can't be approved again
        self.assertEqual(self.merges(), [])

        res = self.approve()  # a fresh approval of the new head
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(self.read_job()["stage"], "merged")
        self.assertEqual([m["sha"] for m in self.merges()], [new])

    def test_a_push_between_looking_and_approving_is_refused(self):
        self.add_job("needs-human")
        seen = self.head()
        self.push_to_pr("pushed while the maintainer looked\n")
        res = self.job_tty("accept", JOB_ID, "--head", seen, lines=[self.head()[:7]])
        self.assertNotEqual(res.returncode, 0)
        self.assertIn(f"not {seen[:7]}", res.stderr)
        self.assertEqual(self.merges(), [])


class GreenMerge(Fixture):
    def test_the_approved_exact_head_merges_once_through_a_normal_github_merge(self):
        self.add_job("needs-human")
        head = self.head()
        res = self.approve()
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(f"merged PR #85 at {head[:7]}", res.stdout)
        job = self.read_job()
        self.assertEqual(job["stage"], "merged")
        merges = self.merges()
        self.assertEqual(len(merges), 1)
        self.assertEqual(merges[0]["sha"], head)
        self.assertIn("--merge", merges[0]["args"])
        self.assertNotIn("--admin", merges[0]["args"])
        self.assertNotIn("--auto", merges[0]["args"])
        approval = json.loads((self.jdir / "approval.json").read_text())
        self.assertEqual((approval["head"], approval["approver"], approval["role"], approval["via"]),
                         (head, "maintainer", "maintain", "terminal"))
        self.assertEqual(approval["merged"]["head"], head)
        self.assertIn(f"for head {head}", (self.jdir / "accept.md").read_text())
        self.assertTrue((self.jdir / "round-1" / "merge-checks.md").exists())
        again = self.job("merge", JOB_ID)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(len(self.merges()), 1)

    def test_factory_syncs_a_moved_base_and_merges_its_own_sync_commit(self):
        self.add_job("needs-human")
        approved = self.head()
        self.move_main()
        res = self.approve()
        self.assertEqual(res.returncode, 0, res.stderr)
        approval = json.loads((self.jdir / "approval.json").read_text())
        self.assertEqual(len(approval["syncs"]), 1)
        synced = approval["syncs"][0]
        self.assertNotEqual(synced, approved)
        origin = ["--git-dir", str(self.origin)]
        self.assertEqual(self.git(self.tmp, *origin, "rev-parse", f"{synced}^1"), approved)
        self.assertIn("main moved", self.git(self.tmp, *origin, "log", "--format=%s", synced))
        self.assertEqual(self.read_job()["stage"], "merged")
        self.assertEqual([m["sha"] for m in self.merges()], [synced])

    def test_a_failing_gate_after_approval_shows_the_gate_not_a_prompt(self):
        self.add_job("needs-human")
        (self.tmp / "gate_rc").write_text("1")
        res = self.approve()
        self.assertEqual(res.returncode, 0, res.stderr)
        job = self.read_job()
        self.assertEqual((job["stage"], job["merge_wait"]["state"]), ("needs-human", "gate-failed"))
        self.assertIsNone(job["approval_wanted"])
        self.assertEqual(self.merges(), [])

    def test_github_refusing_the_merge_is_shown_and_not_bypassed(self):
        self.add_job("needs-human")
        self.state["refuse_merge"] = "GraphQL: Required status check \"release\" is expected. (mergePullRequest)"
        self.write_state()
        res = self.approve()
        self.assertEqual(res.returncode, 0, res.stderr)
        job = self.read_job()
        self.assertEqual((job["stage"], job["merge_wait"]["state"]), ("needs-human", "merge-refused"))
        self.assertIn("Required status check", job["merge_wait"]["text"])
        self.assertEqual(self.merges(), [])
        tries = [c for c in self.calls() if c[:2] == ["pr", "merge"]]
        self.assertEqual(len(tries), 1)
        self.assertFalse(any("--admin" in c for c in tries))


class GuardedWork(Fixture):
    def setUp(self):
        super().setUp()
        workflows = self.wt / ".github" / "workflows"
        workflows.mkdir(parents=True)
        (workflows / "deploy.yml").write_text("name: deploy\n")
        self.git(self.wt, "add", "-A")
        self.git(self.wt, "commit", "-qm", "touch deploy workflow")
        self.git(self.wt, "push", "-q", "origin", BRANCH)

    def test_the_merge_approval_alone_does_not_cover_a_guarded_step(self):
        self.add_job("needs-human")
        res = self.approve(guarded="")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("guarded-lane work", res.stderr)
        self.assertIn(".github/workflows/deploy.yml", res.stderr)
        self.assertFalse((self.jdir / "approval.json").exists())
        self.assertEqual(self.merges(), [])

        res = self.approve(guarded="GUARDED")
        self.assertEqual(res.returncode, 0, res.stderr)
        approval = json.loads((self.jdir / "approval.json").read_text())
        self.assertTrue(approval["guarded"]["reasons"])
        self.assertEqual(self.read_job()["stage"], "merged")
        self.assertEqual(len(self.merges()), 1)


class BoardApproval(Fixture):
    """The real factory/bin/board serving the throwaway project."""

    def setUp(self):
        super().setUp()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.board = subprocess.Popen(
            [sys.executable, str(self.proj / "factory" / "bin" / "board"), "--here", "--no-tailnet",
             "--no-scan", "--port", str(self.port)],
            cwd=self.proj, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(self.stop_board)
        for _ in range(100):
            try:
                self.session = self.get("/api/session")
                break
            except OSError:
                time.sleep(0.1)
        else:
            self.fail("the board didn't start")
        self.project = self.get("/projects.json")["projects"][0]["name"]

    def stop_board(self):
        self.board.terminate()
        self.board.wait(timeout=10)

    def get(self, path):
        with urllib.request.urlopen(f"http://localhost:{self.port}{path}", timeout=10) as r:
            return json.loads(r.read())

    def act(self, **body):
        req = urllib.request.Request(
            f"http://localhost:{self.port}/api/act", data=json.dumps({"project": self.project, "job": JOB_ID, **body}).encode(),
            headers={"Content-Type": "application/json", "X-Factory-Token": self.session["token"],
                     "Origin": f"http://localhost:{self.port}"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def wait_for(self, cond):
        for _ in range(300):
            job = self.read_job()
            if cond(job):
                return job
            time.sleep(0.1)
        log = self.jdir / "runs"
        self.fail(f"timed out; job {self.read_job()['stage']}; logs: "
                  + " ".join(p.read_text() for p in log.glob("*.log")) if log.exists() else "")

    def test_board_accept_needs_the_exact_head_and_merges_it_once(self):
        self.add_job("needs-human")
        head = self.head()
        code, body = self.act(action="accept", confirm=True, text="looks good")
        self.assertEqual(code, 400)
        self.assertIn("exact head", body["error"])
        code, body = self.act(action="accept", confirm=True, head=head, text="looks good")
        self.assertEqual(code, 200, body)
        job = self.wait_for(lambda j: j["stage"] == "merged")
        approval = json.loads((self.jdir / "approval.json").read_text())
        self.assertEqual((approval["via"], approval["head"]), ("board", head))
        self.assertEqual([m["sha"] for m in self.merges()], [head])

    def test_board_check_again_merges_without_a_new_approval(self):
        self.add_job("needs-human")
        head = self.head()
        self.set_checks(head, [{"name": "deploy-simulation", "status": "completed", "conclusion": "failure"}])
        code, body = self.act(action="accept", confirm=True, head=head)
        self.assertEqual(code, 200, body)
        self.wait_for(lambda j: (j.get("merge_wait") or {}).get("state") == "checks-failed")
        code, body = self.act(action="accept", confirm=True, head=head)  # no second approval prompt
        self.assertEqual(code, 400)
        self.assertIn("already approved", body["error"])
        self.assertEqual(self.merges(), [])
        self.set_checks(head, [green("deploy-simulation")])
        code, body = self.act(action="recheck")
        self.assertEqual(code, 200, body)
        self.wait_for(lambda j: j["stage"] == "merged")
        self.assertEqual(len(self.merges()), 1)


if __name__ == "__main__":
    unittest.main()
