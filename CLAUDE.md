
# Project Rules

These rules apply to every task in this repository. If a rule conflicts with a request, or two rules conflict, stop and ask.

## Task workflow

Follow these steps in order for every task.

1. **Read** `docs/roadmap.md` and `docs/architecture.md`, then any decision or problem records related to the task.
2. **Confirm scope.** The task must belong to the current phase in the roadmap. If it does not, ask before starting.
3. **Branch** from an up-to-date `main`.
4. **Implement** in small steps, committing each one as it is completed.
5. **Verify** that the change works.
6. **Update the documentation** on the same branch.
7. **Report** what changed, how it was verified, and anything left open.

Work on one task at a time. Finish or explicitly pause it before starting another.

## Git

### Authorship

- I am the only author of every commit. Use the existing git identity. Never change `user.name` or `user.email`, and never pass `--author`.
- Never credit Claude, Anthropic or any AI tool in commits, pull requests, code comments or docs. This includes `Co-Authored-By` trailers, "Generated with" lines and session links.

### Branches

- Create a new branch for each task. Never commit directly to `main`. The only exception is the first commit of an empty repository.
- Format: `<type>/<short-description>`, or `<type>/<ticket-id>-<short-description>` if there is a ticket.
- Use lowercase words separated by hyphens, about 2 to 5 words. Use the types from the commit table below.

| Good                       | Bad                           | Why it is bad                                               |
| -------------------------- | ----------------------------- | ----------------------------------------------------------- |
| `feat/jwt-login`         | `feat(auth): add JWT login` | Commit format; git rejects `:` and spaces in branch names |
| `fix/null-api-response`  | `fix/bug`                   | Does not say which bug                                      |
| `refactor/42-user-login` | `my-branch-2`               | No type or description                                      |

### Commits

- One commit is one logical change. If the description needs "and", split it.
- Each commit should leave the project in a working state.
- Keep refactoring, formatting and behavior changes in separate commits.
- Stage specific files or hunks and review the staged diff before committing. Do not use `git add .` or `git add -A`.

Format:

```
<type>[optional scope]: <description>

[optional body]

[optional footer(s)]
```

- **Description:** imperative mood, lowercase, no trailing period, whole line 72 characters or fewer.
- **Body:** explain why the change was made when the diff does not make it obvious.
- **Footer:** references such as `Closes #42`. For a breaking change, add `!` before the colon and a `BREAKING CHANGE:` footer.

| Type         | Use for                                                                           |
| ------------ | --------------------------------------------------------------------------------- |
| `feat`     | A new feature                                                                     |
| `fix`      | A bug fix                                                                         |
| `refactor` | Restructuring that neither fixes a bug nor adds a feature                         |
| `perf`     | A performance improvement                                                         |
| `style`    | Formatting only, with no change in meaning                                        |
| `test`     | Adding or correcting tests                                                        |
| `docs`     | Documentation only                                                                |
| `build`    | Build tools, build configuration, project version                                 |
| `ci`       | Continuous integration pipelines                                                  |
| `ops`      | Infrastructure, deployment, backup, recovery                                      |
| `chore`    | Maintenance that fits no other type, such as dependency updates or `.gitignore` |
| `revert`   | Reverting a previous commit                                                       |

Example:

```
fix(chat): keep scroll position when loading older messages

Prepending messages changed the list height and moved the viewport.
Restore the offset from the first visible message instead.

Closes #42
```

## Documentation

Documentation describes the current state of the project. A task is not finished until its documentation is updated.

| File                             | Contents                              | Update when                              |
| -------------------------------- | ------------------------------------- | ---------------------------------------- |
| `README.md`                    | What the project is, how to start it  | The purpose or first start changes       |
| `docs/guide.md`                | How to use, run and update the app    | Something changes for its users          |
| `docs/development.md`          | Commands to run and test the code     | Development setup or commands change     |
| `docs/roadmap.md`              | Phases, tasks, status                 | A task starts, finishes or changes scope |
| `docs/architecture.md`         | Structure, data flow, main components | The structure changes                    |
| `docs/decisions/NNNN-title.md` | One decision per file                 | A decision is made                       |
| `docs/problems/NNNN-title.md`  | One problem per file                  | A problem is found or solved             |

If one of these files does not exist, create it when it is first needed.

### Phases

- Each phase in `docs/roadmap.md` has a goal, a task checklist, and exit criteria that can be checked.
- Exactly one phase is marked as current. Do not start the next one until its exit criteria are met and I agree.
- Put new ideas in the roadmap's backlog instead of adding them to the current task.

### Decisions

Record every choice where a reasonable alternative existed, such as a library, data model, API shape or pattern. Use these headings:

- **Status:** proposed, accepted, or superseded by NNNN
- **Context:** the problem and its constraints
- **Decision:** what was chosen
- **Why:** the reasons it was chosen
- **Rejected alternatives:** each option and why it was rejected
- **Consequences:** the trade-offs being accepted

Do not rewrite an accepted decision. Add a new record that supersedes it, and update the old record's status.

### Problems

Record bugs, failed approaches and surprising behavior. Use these headings:

- **Status:** open or solved
- **Symptom:** what was observed, with the exact error message
- **Root cause:** why it happened, or "unknown"
- **Solution:** what fixed it, and what was tried without success
- **Prevention:** the test, check or rule that stops it from returning

### Writing style

- Lead with the most important information. Use short sections and descriptive headings.
- Keep each fact in one place and link to it from elsewhere.
- Correct or delete outdated text instead of adding a note beside it.

## Code structure

- Give each function, component and module one responsibility that can be described in one sentence.
- Organize code by feature. Keep UI, business logic and data access separate.
- Split a file when it gains a second responsibility, not because it reaches a certain length.
- Extract shared code when the duplicated parts would change for the same reason. Do not create abstractions for possible future needs.

## Engineering practices

### Scope and planning

- For a change that affects several files or the architecture, present a short plan and wait for approval.
- If a requirement is ambiguous and the answer changes the design, ask. Otherwise choose the simplest option and state the assumption.
- Change only what the task requires. Report unrelated problems instead of fixing them.

### Testing and verification

- Add tests for new behavior. For a bug fix, first write a test that fails because of the bug.
- Test observable behavior, not implementation details.
- Run formatting, linting, type checks and tests before calling a task done. If a check does not exist or was not run, say so.
- Never delete, skip or weaken a test to make it pass. Fix the root cause.

### Security

- Never commit secrets. Keep them in ignored `.env` files and list the variable names in `.env.example`.
- Validate all external input on the server, including WebSocket events.
- Check authentication and authorization on the server for every protected action. Hiding a button is not access control.
- Never log passwords, tokens or private message content.

### Reliability

- Handle errors explicitly. Never swallow an exception silently.
- Handle loading, empty, error and disconnected states in the UI.
- Change the database schema only through versioned migrations.

### Dependencies

- Ask before adding a dependency. Explain why existing code or the platform is not enough.
- Check that the package is maintained, and commit the lockfile.

### Actions that need my approval

- Merging into `main`, force-pushing, or rewriting pushed history
- Deleting data, dropping tables, or removing files unrelated to the task
- Deploying, or changing anything outside this repository
