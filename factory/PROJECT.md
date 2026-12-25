# ePaperclip's own rules

- Follow AGENTS.md as the canonical repository authority. Factory is a development workflow only.
- Agents never approve or merge. A maintainer approves one exact pull request head in Factory; a new push needs a new approval, and guarded-lane work needs its own.
- Accepting a waiting pull request as it is: tell the person to press Accept on the board or run `factory/bin/job accept <n>` in their own terminal. Never do it for them, even when they say so.
- Agents push only their own `factory/<job-id>` branch. Factory never deploys.
- Never change the shared memory workspace or server, and never print its key.
- Keep each task group in this project, and don't move existing jobs without direction. Don't bypass dependencies, start dates or approvals. Only a person approves a held start or closes a finished group.
