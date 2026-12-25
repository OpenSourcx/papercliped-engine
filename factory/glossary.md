# Glossary

One meaning per word, in code, docs and on the board.

- **Project:** a repository that has Factory installed.
- **Job:** one issue being turned into one reviewed change. It has one branch and one folder.
- **Job type:** what a project adds to a kind of job: reviewers, checks, models, a target branch. A job
  without one is a `change`.
- **Phase:** one of the fixed parts every job goes through, whatever its type or repository. A phase
  covers one or more stages. No setting skips one.
- **Job Group:** jobs of one project that belong together. In code and commands: `group`. The board
  calls it a task group. A **delivery group** ships one pull request for all of its jobs.
- **Member:** a job in a group.
- **Spec:** what a job must achieve, as acceptance criteria that can be checked. The builder works
  from it and the approver checks against it.
- **Stage:** where a job is, from `intake` to `merged`.
- **Round:** one build, gate and review pass. A job has a limited number.
- **Step:** one piece of work given to one role, such as "review the code in round 2". A line of the
  build checklist is a *checklist step*, always with that word.
- **Role:** the part an agent plays: intake, spec writer, builder, a reviewer or approver.
- **Model:** what answers for a role, such as `claude:sonnet`. A role can name several, tried in order.
- **Agent:** a model at work on one step, with the tools its role may use.
- **Runner:** decides what happens next to a job and records it.
- **Worker:** carries out one step. It never changes a stage, approves or merges.
- **Lease:** a worker's numbered, time-limited right to a step.
- **Claim:** which Runner process drives a job. One at a time.
- **Check:** one test or rule of the project's own, or one GitHub runs on a pull request.
- **Checkpoint:** a checklist step that is done, with its evidence.
- **Gate:** the project's own checks, run by Factory on an exact commit. No model takes part.
- **Review:** a reviewer's verdict, PASS or CHANGES, on an exact commit.
- **Approval:** permission to merge an exact commit, from the approver or from a person (**Accept**).
- **Start approval:** a person's permission for a group member to start. It says nothing about merging.
- **Integrated:** a member's reviewed commit is on its group's local branch. Not on `main` yet.
- **Merged:** the change is on the project's target branch on GitHub.
- **Target branch:** the branch a job is built against and merged into, fixed when the job is created.
- **Release:** taking the target branch to the release branch. A person does it; Factory never does.
- **Broker:** the separate program that holds the GitHub App's key and acts as the App.
- **Escalation:** handing a job to a person, at stage `needs-human`.
- **Handoff:** the moment a job starts waiting on you, with its reason and what you can do. The board
  can chime for it.
- **Skill:** written guidance a role can load. It never gives a role tools, permissions or approvals.
- **Lesson:** a short note from a job that had trouble, shown to later jobs like it.
