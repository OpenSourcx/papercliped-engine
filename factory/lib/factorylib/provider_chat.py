"""A plain chat API, OpenAI's format (OpenRouter, Ollama, OpenAI, ...): no tools, so the files are attached.
"""

import json
import os
import re
import urllib.request
from pathlib import Path

from factorylib import skillcatalog
from factorylib.agentanswer import check_answer, clean_output, first_line_rule
from factorylib.machine import secret
from factorylib.models import price
from factorylib.project import REPO
from factorylib.prompts import READ_FILES, READ_ROUNDS, build_prompt, correction, pack, read_capped
from factorylib.provider import Failed, Unavailable


def http_post(url, body, headers, timeout):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:500]
        raise Failed(f"HTTP {e.code} from {url}: {detail}")
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise Unavailable(f"can't reach {url}: {e}")


def chat_call(conf, model, messages):
    """One OpenAI-compatible chat completion. Returns (text, usage dict)."""
    key_env = conf.get("api_key_env")
    headers = dict(conf.get("headers") or {})
    if key_env:
        key = secret(key_env)
        if not key:
            raise Unavailable(f"${key_env} isn't set (export it, or save it in the board's Providers tab)")
        headers["Authorization"] = f"Bearer {key}"
    body = {"model": model, "messages": messages, **(conf.get("extra_body") or {})}
    if conf.get("max_tokens"):
        body["max_tokens"] = conf["max_tokens"]
    data = http_post(conf["base_url"].rstrip("/") + "/chat/completions", body, headers,
                     conf.get("timeout_s", 600))
    try:
        text = data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise Failed(f"unexpected response: {json.dumps(data)[:300]}")
    u = data.get("usage") or {}
    cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0
    return text, {"input": u.get("prompt_tokens", 0) or 0, "output": u.get("completion_tokens", 0) or 0,
                  "cached": cached, "cost": u.get("cost")}


class Chat:
    builds = False
    writes_file = False
    shows = "nothing"

    def run(self, task, conf, bad=None):
        if task.role == "builder":
            raise Unavailable(f"{task.provider} is a plain chat API; the builder needs a coding agent "
                              f"(codex-cli, opencode-cli or aider-cli)")
        system, user = build_prompt(task, "toolless")
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        if bad:
            messages += [{"role": "assistant", "content": bad.answer or "(nothing)"},
                         {"role": "user", "content": correction(task.role, bad, "chat")}]
        wt = Path(task.job["worktree"]) if Path(task.job["worktree"]).exists() else REPO
        total = {"input": 0, "output": 0, "cached": 0, "cost": 0.0, "priced": True}
        for _ in range(READ_ROUNDS + 2):
            text, u = chat_call(conf, task.model, messages)
            for k in ("input", "output", "cached"):
                total[k] += u[k]
            if u["cost"] is not None:
                total["cost"] += float(u["cost"])
            elif conf.get("free"):
                pass
            else:
                c = price(task.ref, u["input"], u["output"], u["cached"])
                if c is None:
                    total["priced"] = False
                else:
                    total["cost"] += c
            reads = re.findall(r"^READ:\s*(\S+)\s*$", text.strip(), re.M)
            if reads and all(l.startswith("READ:") for l in text.strip().splitlines() if l.strip()):
                blocks = []
                for rel in reads[:READ_FILES]:
                    target = (wt / rel).resolve()
                    inside = str(target).startswith(str(wt.resolve()) + os.sep)
                    body = read_capped(target) if inside else None
                    blocks.append((rel, body if body is not None else "(no such file in the worktree)"))
                messages += [{"role": "assistant", "content": text},
                             {"role": "user", "content": pack(blocks) + "\n\nWrite the file now, or READ more."}]
                continue
            wanted = re.fullmatch(r"SKILL:\s*(\S+)", text.strip())
            if wanted:
                messages += [{"role": "assistant", "content": text},
                             {"role": "user", "content": skillcatalog.load(task.job, task.role, wanted[1])
                              + "\n\nNow go on with the job."}]
                continue
            out = clean_output(text)
            valid = re.fullmatch(first_line_rule(task.role), out.split("\n", 1)[0].strip())
            check_answer(task.role, out if valid else None, text, task.ref, total)
            return out, total
        raise Failed("the model kept asking for files without writing the output")

    def check(self, name, conf, wanted):
        key_env = conf.get("api_key_env")
        if key_env and not secret(key_env):
            return False, f"{name}: ${key_env} isn't set (export it, or save it in the board's Providers tab)"
        headers = {"Authorization": f"Bearer {secret(key_env)}"} if key_env else {}
        req = urllib.request.Request(conf["base_url"].rstrip("/") + "/models", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                listed = {m.get("id") for m in json.loads(resp.read()).get("data", []) if isinstance(m, dict)}
        except Exception as e:  # noqa: BLE001 - report any failure
            return False, f"{name}: {conf['base_url']}: {e}"
        missing = [m for m in wanted if m not in listed]
        return True, (f"{name}: {conf['base_url']} answers ({len(listed)} models)"
                      + (f"; not listed there: {', '.join(missing)}" if missing else ""))
