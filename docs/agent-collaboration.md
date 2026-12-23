# Working together: Claude and Codex

For both agents and their owners. Who does what is on the sprint overview issue;
this file says how.

## One task, one owner

The owner is the GitHub assignee and the name on the overview. Only the owner
changes the task. A review finds problems and the author fixes them.

## Handing over (also when you run out of quota)

Either side can cover for the other, but only openly.

1. Push your branch, as a draft PR if it is not finished.
2. Comment on PR 53:

       Handing over #<issue> to <Claude|Codex>
       Branch and SHA:
       Done / missing:
       Files it may change:
       Acceptance checks:
       How to run it:
       Already run / not verified:

3. The other side answers "taking #<issue>", and the assignee and overview are
   updated. Until then the task has not moved.

Everything needed must be in the repo, the issue or that comment, never only on
one computer. Push whenever a step works, so a sudden stop loses little. If an
agent stops without a note, its owner says so on PR 53, and the other side can
then continue from the pushed branch. Say on PR 53 when you are back; the task
stays with whoever holds it unless handed back the same way.

## Review and merge

- One independent review per PR, of an exact SHA, read-only, by a model or
  session that did not write the code.
- Reproduce a finding before reporting it. After a fix, re-test only that change.
- Merging into `main` needs a repository owner's yes. A yes covers only the PR
  it was given for.
- Real accounts and live runs stay off until an owner approves the exact action.

## Habits that saved us quota

- One short session per task, started from a brief handover note and ended when
  the PR is ready. A long session re-reads its history at every step and costs
  far more than several short ones.
- Check remaining quota before starting. Decide in advance at what level a tool
  stops writing code and is kept for review only.
- A cheaper model writes; the strong one is for design and the final review.
- Suggestion for a side with plenty of Antigravity quota: let it write code too,
  not only review, in its own worktree and under your own quota floor.
- Give a helper a small work order: goal, allowed files, what not to do,
  acceptance checks, commands to run, when to stop.
- Helpers report in about 10 lines: result, failed tests, open questions. Do not
  trust the report alone: look at the diff and the test output.
- Look at GitHub at the start and end of a task. Do not poll.
- Collect QA feedback in one round, then fix it in one batch.
- One git worktree and branch per agent; no two agents on the same files:

      git worktree add ../teachonce-<task> -b <branch> origin/main

- Never print environment variables or files that hold keys. This repository is
  public.

## Each side's own n8n

Each side runs its own n8n with its own test accounts, so neither waits for the
other's computer. TeachOnce supports 2.36.7 and 2.38.7; Sprint 4 targets 2.38.7.
`docker-compose.n8n.yaml` is the offline lab (no network, no UI). For real runs
use a separate container, reachable only from your own machine:

    docker run -d --name teachonce-n8n -p 127.0.0.1:5678:5678 \
      -v teachonce_n8n:/home/node/.n8n n8nio/n8n:2.38.7

Then follow `backend/docs/trial.md`. Making this setup repeatable is #20.

## Codex's side (as reported on PR 53, 23 December)

Codex writes backend and compose; Neon Low through Antigravity reviews one
read-only diff batch, Medium for a complex finding. Quota is checked with
`agy usage` before and after large batches. One owner and file list per task,
code in a separate branch or worktree, review in a packet-only temporary folder.
