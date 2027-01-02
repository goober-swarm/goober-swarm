The swarm is also an MCP server, so an AI client (Claude, Cursor, …) can hand work to it.

## Connect {#connect}

The client needs the swarm's service token. Show it on the computer that runs the swarm, and keep it private:

```bash
./vm.sh ssh -t 'cd /mnt/orchestrator && python3 auth_cli.py show-token'
```

Then give the client the address and the token:

```json
{
  "mcpServers": {
    "goober-swarm": {
      "type": "http",
      "url": "http://127.0.0.1:5762/mcp",
      "headers": { "Authorization": "Bearer YOUR_TOKEN" }
    }
  }
}
```

Without the right token, every request is refused. **Copy MCP JSON** (web app → ⚙ Settings → AI clients) copies only the address, so add
the `headers` part yourself. A leaked token can be [replaced](vm-access.html#web-login).

Streamable HTTP is at `/mcp`; legacy SSE clients use `http://127.0.0.1:5762/sse`. The SDK accepts only
`127.0.0.1`, `localhost` and `[::1]` Host headers, with matching loopback HTTP Origins (DNS-rebinding protection).
Connect through the host's forwarded loopback URL shown above; a Tailscale hostname/IP is not an accepted MCP
origin. That check is against web pages in a browser; the token is what keeps other programs out. The MCP listener binds to all guest
interfaces, so devices on your tailnet can reach the port, but not use it without the token.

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

## Library {#library}

`library` gives a task background that the Goobers look up when they need it, so the goal can stay short:

```json
{
  "people/ada": {"about": "Ada, lead of the billing team", "text": "…"},
  "decisions/errors": {"about": "How we handle errors, decided in March", "text": "…"}
}
```

| Put it in | When |
|---|---|
| the goal | every Goober needs it: what to do, and the rules that always apply |
| a context file | it is something to work on, and is read as a whole |
| a library page | it is something to look up, and most of the work doesn't need it |

- At most 200 pages, 20 kB each and 1 MB together. Many small pages work best. Names follow the rules for context files. A page that
  breaks a rule stops the call with a message, and no task starts.
- `about` is one line of at most 150 characters. A page can also be just its text: then `about` is its first line.
- The Goobers see the list of pages in their prompt. When it gets longer than about 2,000 characters, they see the folders instead.
- They look things up with `goober_know`: nothing for the list, a folder (`people`), a page (`people/ada`, or `ada` when only one page
  has that name), or a question (`who decides about refunds?`). A question is matched by its words, without a model, so use the words
  in `about` that someone would ask with. A long page comes in parts: `people/ada:2` is the second one.
- Helpers in the same task have the same pages. The task's log shows who looked up what, and which pages they got.
- Looking something up counts as [reading a stranger's text](security.html#reading), like a context file. A page can't allow anything.
- The pages are deleted when the task ends, and kept while it is paused. No other task can read them.
