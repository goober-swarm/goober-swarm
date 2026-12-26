The swarm is also an MCP server, so an AI client (Claude, Cursor, …) can hand work to it.

## Connect {#connect}

```json
{
  "mcpServers": {
    "goober-swarm": { "type": "http", "url": "http://127.0.0.1:5762/mcp" }
  }
}
```

Streamable HTTP is at `/mcp`; legacy SSE clients use `http://127.0.0.1:5762/sse`. The SDK accepts only
`127.0.0.1`, `localhost` and `[::1]` Host headers, with matching loopback HTTP Origins (DNS-rebinding protection).
Connect through the host's forwarded loopback URL shown above; a Tailscale hostname/IP is not an accepted MCP
origin. This is a browser/DNS-rebinding guard, **not client authentication**: a non-browser client can supply its
own Host and Origin headers. The MCP listener binds to all guest interfaces, so tailnet network access is still
possible; treat every tailnet member as trusted. The **Copy MCP JSON** button (web app → ⚙ Settings → AI clients) copies the snippet.

## Tools {#tools}

Generated from the `@mcp.tool` functions in `orchestrator/main.py`.

{{mcp_tools}}

## Typical flow {#flow}

1. `submit_task(goal)` returns the `task_id` as structured content, next to the text `Submitted task …`.
2. Poll `get_task(task_id)`. While the status is `RUNNING` or `PAUSED`, the task isn't over.
3. At `DONE`, `final_output` is the result. At `FAILED` or `BLOCKED`, `error` says why.
4. Optionally `git_push_changes(message)`.

`reason` also explains a `PAUSED` task, and a `RUNNING` one that waits for a person. A paused task may stay so until someone answers in the
app: use `cancel_task(task_id)` if you can't wait. There is no `PENDING`: a new task is `RUNNING` at once.

## JSON answers {#json}

With `submit_task(goal, output_format="json")` the Goober answers with one JSON value. It can't change files or use git in such a task. The
swarm checks the answer and asks once more if it isn't valid JSON. If the second one isn't either, the task ends as `FAILED` and
`final_output` keeps the raw answer.

## Tasks that ask nobody {#deny-all}

With `submit_task(goal, deny_all=true)` you aren't asked to allow a step or to answer a question in that task, not in the app, on the phone
or in Telegram. A step that would need your permission (a command that isn't on your allowlist, cloning, a pull request) is refused at once and
noted in the task. The Goober is told, and goes on without it. What needs no permission works as always, and your other tasks ask you as before.
A site that isn't on the list is still asked about, because that list belongs to the whole swarm. Use it for work that only needs an answer,
such as writing, handed in by a program.

## Context files {#context}

`context_files` gives a task its own text files: `{"context/brief.md": "…"}`.

- At most 20 files, 200 kB each and 1 MB together. Names are relative paths, without `..`, backslashes, drive letters or names that start
  with a dot. A file that breaks a rule stops the call with a message, and no task starts.
- They are kept outside the repository, so they are never committed. Goobers read them as `task-context/<name>`. Commands can't open them.
- Reading one counts as [reading a stranger's text](security.html#reading): the swarm then asks you before risky steps.
- They are deleted when the task ends, and kept while it is paused. So a task that had files can't be continued after it ended: submit a
  new one with the files.
