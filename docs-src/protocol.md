Goobers never touch files or git themselves: they work only through the `goober` MCP server's tool calls
(`goober_read`, `goober_edit`, `goober_write`, `goober_run`, `goober_git` and the rest; the full list with
descriptions is in `orchestrator/goober_tools.py`), and the orchestrator carries each call out.

The `@READ`/`@EDIT`/… tag syntax (UCP-1) is no longer written by Goobers. It survives in exactly two places:

- **the turn log** — every tool call is recorded in its turn's log as the tag it stands for
  (`goober_read` → `@READ`, `goober_git (commit)` → `@GIT:COMMIT:message`), which the reply-based checks read;
- **scripted test Goobers** — which still answer in `@` tags.

If a Goober writes `@` tags as text in a reply, they do nothing and the Goober is told so. Where this page quotes
tag syntax below, it documents the log format and the scripted-test format — never what a real Goober types.

## Tags — UCP-1 (the internal log format) {#tags}

{{tags}}

The table above is generated from `protocol.TAG_LINES` in `orchestrator/protocol.py`: it names the tag each tool
call is logged as, and who may make the call. `goober_read` of `src/hello.py` is logged as `@READ:src/hello.py`;
`goober_edit` as `@EDIT:src/hello.py` with its SEARCH/REPLACE hunk; `goober_write` as `@WRITE:src/hello.py`
followed by the full file; `goober_git (commit)` as `@GIT:COMMIT:message`. Tags must start a line; everything
else in a scripted test Goober's reply is ignored.

`@SHOT` — what `goober_shot` is logged as: the page at phone size, then click a button and record its animation:

```text
@SHOT:demos/pricing/index.html mobile | click #billing-switch; record 6 250
```

`@WRITE` — what `goober_write` is logged as, with the **full** file in a fenced block:

```text
@WRITE:src/hello.py
```python
def hello(name):
    return f"Hello, {name}!"
```
@DONE:Added hello()
```

`@EDIT` changes part of an existing file. Each hunk's SEARCH text must match exactly once; if any hunk doesn't,
nothing is changed:

```text
@EDIT:src/hello.py
```
<<<<<<< SEARCH
    return f"Hello, {name}!"
=======
    return f"Hello, {name}! 👋"
>>>>>>> REPLACE
```
```

`@RUN` — what `goober_run` is logged as: a multi-line command as a heredoc (`@RUN:python3 - <<'PY'`, the script,
then `PY`) or as `@RUN:` followed by a fenced block.

`@READ:path` — what `goober_read` is logged as: small files come back whole. A big file comes back as its first
lines, numbered, with the line range to ask for next; `@READ:path:200-400` returns just those lines.

## What the orchestrator does {#execution}

- `goober_read`, `goober_search`, `goober_diff`, `goober_fetch`, `goober_run`, `goober_shot` and `goober_git`
  results, and any write errors, come back to the same Goober on its next turn. One turn's results are capped at
  60,000 characters. A helper's `goober_done` sent in the same turn as its reads is held until it has seen their
  results.
- Tool-call markup that some models leak after a call (`</tool_call:…>` and the like) is removed before anything runs.
- `goober_split` creates a [subtask](concepts.html#subtasks) and the orchestrator [chooses](concepts.html#choosing)
  who does it; `goober_to` gives it to one named teammate. Helpers can't use either. A lead that splits again while
  parts are running is told which are still open; `goober_cancel:s4,s5` stops the ones it no longer needs (their
  late reports are ignored). Messages meant for the lead follow it when the lead changes.
- Changing how a Goober's CLI is run? `goober_run` the exact command with a trivial prompt before proposing it: a
  flag that appears in `--help` can still reject the value you give it.
- `goober_run` and `goober_serve` follow your [run permissions](concepts.html#running), but these permissions are
  authorization prompts, not a sandbox. Both currently launch shell commands directly as `aiuser` in the VM; the
  general command path is not connected to `RestrictedExecutor`/Bubblewrap. Environment-variable filtering does not
  stop a command from reading files that `aiuser` can access, including credential stores, CLI login state, browser
  data, and the mounted orchestrator source. Treat commands and repository scripts as fully trusted code; do not
  run untrusted repositories or commands here. `goober_serve` processes are stopped when the task ends, but that
  lifecycle does not provide filesystem or privilege isolation.
- `goober_shot` screenshots a repo file or `http://localhost:PORT` ([seeing the work](concepts.html#seeing));
  `goober_fetch` renders a web page in the same browser and returns it as markdown, marked as untrusted data. The
  initial URL is checked, but redirects and subresource requests are not independently checked, and DNS may change
  before Chrome connects. This is not a complete SSRF boundary; do not use either command with untrusted
  destinations.
- `goober_ask` puts a question to you and waits; your answer goes to the asker.
- A helper's `goober_done` / `goober_blocked` goes back to the lead with a list of parts still running.
- The lead's `goober_done` finishes the task once all delegated parts have reported.
- Paths are relative to the active repo; nothing outside the workspace (or secret files) can be read or written.

## Prompts {#prompts}

The lead is told its teammates' talents, the repo tree, the goal, the subtasks so far and the latest message, and to
delegate only sizeable independent parts. A helper sees the overall goal as context, its own brief, and the rule to do
only that part. See `build_prompt` in `orchestrator/protocol.py`.

## Limits {#limits}

{{limits}}
