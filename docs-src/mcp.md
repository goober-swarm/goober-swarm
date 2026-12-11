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

1. `submit_task(goal)` returns a task id.
2. Poll `get_swarm_status()` until the task is `DONE`; read `get_conversation_log()` for what happened.
3. Optionally `git_push_changes(message)`.
