Each Goober is one CLI with a name, a provider, a default model and talents. The list below is generated from
`orchestrator/agents.py`, so it's always current. Free tiers and model line-ups change often: use **Ping** to see
what works right now.

## Free or paid {#cost}

Most Goobers cost nothing. A few CLIs have **no free tier at all**: they're in the roster because they're good, but
they only join once you sign in with a paid plan (or save a paid API key). Until then they show as *needs sign-in* and
the swarm never picks them. Once signed in, the **Paid Goobers** setting (⚙) decides how they're used: by default
**only when no free Goober fits**, so your subscription isn't spent on what a free model could do. Conversations
(chat) only include paid Goobers if you set it to *like any other Goober*.

{{cost}}

Free tiers change often (this list was checked in December 2026). The provider's own page is what counts.

## Roster {#roster}

{{roster}}

## Model overrides {#model-overrides}

In **🧰 Swarm tools → Saved keys & models**, pick a Goober and enter a model id (saved as `<NAME>_MODEL`, for example `SPLAT_MODEL=opencode/hy4-flash-free`) to give a Goober a different
model. If an OpenCode free model rotates out of the pool, the Goober automatically falls back to the next free one.

**Groq's free tier** works too: save a `GROQ_API_KEY` (free at console.groq.com). Groq's free plan now has three
dedicated Goobers — **FROB**, **GROMP** and **QUORB** — each limited to 10 RPM / 100 RPD / 8K TPM / 200K TPD
(per [Groq's rate limits](https://console.groq.com/docs/rate-limits)). That 8K tokens/minute cap is less than
OpenCode's own instructions and tool list (12,000–16,000), so Groq models run as a slim OpenCode agent
(`goober-slim`: a short prompt, no OpenCode tools; the swarm adds it to `~/.config/opencode/opencode.json`). The
Goober loses nothing: it works through the swarm's own commands (`goober_read`, `goober_write`, `goober_run`). A big task can still go
over the minute's limit: the swarm then treats it like any rate limit and gives the work to another Goober.

## Adding a Goober {#adding}

See [Development](development.html#add-goober).
