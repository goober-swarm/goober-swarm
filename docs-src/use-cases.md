# Use cases {#use-cases}

What can the swarm actually do today for marketing, social, a blog, design, documents, email and calendar, a
personal assistant, and research? This page answers that with the built-in tools only: no extra integrations, no
accounts, no keys.

**Scope and method.** The tool claims below are checked against `TOOLS` in `orchestrator/goober_tools.py`, not guessed. Every Goober can use `goober_read`, `goober_edit`, `goober_write`, `goober_run`, `goober_search`, `goober_diff`, `goober_shot`, `goober_show`, `goober_serve`, `goober_job`, `goober_fetch`, `goober_web`, `goober_consult`, `goober_ask`, `goober_git`, `goober_note`, `goober_wait`, `goober_handoff`, `goober_done` and `goober_blocked`, and `goober_know` when the task came with a [library](mcp.html#library); a lead also has `goober_split`, `goober_cancel` and `goober_to` for coordinating parts ([the UCP-1 tag list](protocol.html#tags) is generated from the same source — it is the orchestrator's internal log format and the format of scripted test Goobers, not what Goobers write). In short:

- `goober_read`/`goober_search`/`goober_diff` inspect the repo; `goober_edit`/`goober_write` change it.
- `goober_run` runs a shell command in the [sandbox](concepts.html#sandbox), if your run mode allows it; `goober_job` does the same for work that takes up to 24 hours.
- `goober_serve` starts a local dev server; `goober_shot` sees a repo page or that local server (layout report and image);
  `goober_show` shows an image, GIF, video or sound to you.
- `goober_fetch` reads a web page as markdown; `goober_web` searches the web.
- `goober_git` works on the repo (status, commit, pull request, issue, comment); `goober_ask` asks you a question, and `goober_consult` asks a teammate.
- Nothing in that list posts to a social network, sends email, books a meeting, or spends money.

✅ works today · ◐ partly · ✗ not yet. Every ✗ links an open issue that would close the gap.

## Marketing {#marketing}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Marketing | ✅ Drafts: the marketing templates write landing-page copy, an SEO audit, competitor research, social drafts and a newsletter (Markdown + HTML) to `marketing/`, indexed in `marketing/README.md` ([#54](https://github.com/goober-swarm/goober-swarm/issues/54)). Read the repo with `goober_read`/`goober_search`, a named site with `goober_fetch`, a page with `goober_shot`, and write drafts with `goober_write`/`goober_edit`. | ◐ A campaign landing page as static HTML/CSS, previewed with `goober_serve` and `goober_shot`. | ✗ Publishing the campaign: [#57](https://github.com/goober-swarm/goober-swarm/issues/57). ✗ Running ads or spending: [#58](https://github.com/goober-swarm/goober-swarm/issues/58). | Marketing support is deliberately draft-only: no tool posts, publishes or buys anything, and a task has no ad account or budget. |

## Social {#social}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Social | ✅ Drafts kept within each platform's length limits (X 280, Threads 500, Bluesky 300, Mastodon 500, LinkedIn 3000, Instagram 2200), from the social template or any task. | ◐ Images or a GIF for a post, made locally with ImageMagick/ffmpeg (`goober_run`) and shown with `goober_show`; a thread drafted as a set of files. | ✗ Posting or scheduling to a network: [#57](https://github.com/goober-swarm/goober-swarm/issues/57). | No connected social account and no posting tool; `goober_git` only touches the repo, and a task may not publish for real. |

## Blog {#blog}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Blog | ✅ Write and edit posts as Markdown or HTML, keep them in the repo, and preview them with `goober_serve` + `goober_shot`. | ◐ A static blog page in HTML/CSS, with its layout checked by `goober_shot` and its images prepared with `goober_run`. | ✗ Publishing or scheduling the post: [#57](https://github.com/goober-swarm/goober-swarm/issues/57). | There is no publish or schedule tool and no site account; the files are ready for you to publish yourself. |

## Design {#design}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Design | ✅ Build static HTML/CSS/JS interfaces; `goober_serve` a preview, `goober_shot` it (layout report + screenshot), then fix and repeat. Make, crop, convert images and GIFs with ImageMagick/ffmpeg via `goober_run` and show them with `goober_show`. | ◐ Design judgement and a reusable design system: the tools give feedback (a11y and layout reports, screenshots), not taste. Tracked in [#53](https://github.com/goober-swarm/goober-swarm/issues/53). | ✗ Generating original images or artwork: [#52](https://github.com/goober-swarm/goober-swarm/issues/52). | `goober_shot` only sees a repo file or a local server, not a live design tool; `goober_run` has local converters, not an image-generation model. |

## Documents {#documents}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Documents | ✅ Write and edit text: Markdown, HTML, code, CSV, JSON and plain text with `goober_write`/`goober_edit`, and read it back with `goober_read`. | ◐ Simple tables as CSV or HTML; a printable HTML page; conversion between image formats. Office formats are not handled. | ✗ Reading or writing PDF, DOCX, XLSX and similar: [#50](https://github.com/goober-swarm/goober-swarm/issues/50). | The tool set has no office-document library or converter tool; only text files and image conversion are covered. |

## Email and calendar {#email-calendar}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Email and calendar | ✅ Draft an email, a reply or an agenda as text in a file. | ◐ Nothing is connected: no inbox, no calendar, no contacts. | ✗ Sending email, reading mail, creating calendar events or reminders: [#56](https://github.com/goober-swarm/goober-swarm/issues/56). | No email or calendar tool in `orchestrator/goober_tools.py`; a task has no account or credentials, and nothing may be sent for real. |

## Personal assistant {#personal-assistant}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Personal assistant | ✅ Within one task: research something, draft a plan or a message, and leave files for you to review. | ◐ A conversation task keeps context while it stays open. | ✗ Reminders, scheduling across time, messaging you, and memory between tasks: [#49](https://github.com/goober-swarm/goober-swarm/issues/49). | Tasks have no persistent personal context and no scheduler, and there is no messaging account. |

## Research {#research}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Research | ✅ Search with `goober_web`, read pages as markdown with `goober_fetch`, read local sources with `goober_read`, and write a cited summary with `goober_write`; save notes in the repo with `goober_git`. | ◐ Pulling facts out of long pages by reading the fetched markdown, and comparing several sources; a quick screenshot of a page you serve locally. | ✗ Structured data extraction (typed tables or records from pages) and interactive browsing (clicking, logging in, filling forms): [#51](https://github.com/goober-swarm/goober-swarm/issues/51). | `goober_fetch` renders a page but returns markdown and keeps no interactive session; `goober_shot` only targets a repo file or localhost, so it cannot drive a live site. |

## The gap in one line {#gaps}

The swarm is strong at producing and checking **local artifacts** (text, code, pages, images, screenshots), and weak
at **acting in the world** (publishing, sending, scheduling, buying, or driving another service's UI). The linked
issues above are where that changes; until then, a Goober drafts and you decide.
