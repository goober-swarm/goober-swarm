# Use cases {#use-cases}

What can the swarm actually do today for marketing, social, a blog, design, documents, email and calendar, a
personal assistant, and research? This page answers that with the built-in tools only: no extra integrations, no
accounts, no keys.

**Scope and method.** The tool claims below are checked against `TAG_LINES` in `orchestrator/protocol.py`, not
guessed. Every Goober can use `@READ`, `@EDIT`, `@WRITE`, `@RUN`, `@SEARCH`, `@DIFF`, `@SHOT`, `@SHOW`, `@SERVE`,
`@FETCH`, `@WEB`, `@ASK`, `@GIT`, `@NOTE`, `@DONE` and `@BLOCKED`; a lead also has `@SPLIT`, `@CANCEL`, `@WAIT` and
`@TO` for coordinating parts ([the tag list](protocol.html#tags) is generated from that same list). In short:

- `@READ`/`@SEARCH`/`@DIFF` inspect the repo; `@EDIT`/`@WRITE` change it.
- `@RUN` runs a shell command in the VM, subject to the run-mode policy.
- `@SERVE` starts a local dev server; `@SHOT` sees a repo page or that local server (layout report and image);
  `@SHOW` shows an image, GIF or video to you.
- `@FETCH` reads a web page as markdown; `@WEB` searches the web.
- `@GIT` works on the repo (status, commit, pull request, issue, comment); `@ASK` asks you a question.
- Nothing in that list posts to a social network, sends email, books a meeting, or spends money.

✅ works today · ◐ partly · ✗ not yet. Every ✗ links an open issue that would close the gap.

## Marketing {#marketing}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Marketing | ✅ Drafts: the marketing templates write landing-page copy, an SEO audit, competitor research, social drafts and a newsletter (Markdown + HTML) to `marketing/`, indexed in `marketing/README.md` ([#54](https://github.com/goober-swarm/goober-swarm/issues/54)). Read the repo with `@READ`/`@SEARCH`, a named site with `@FETCH`, a page with `@SHOT`, and write drafts with `@WRITE`/`@EDIT`. | ◐ A campaign landing page as static HTML/CSS, previewed with `@SERVE` and `@SHOT`. | ✗ Publishing the campaign: [#57](https://github.com/goober-swarm/goober-swarm/issues/57). ✗ Running ads or spending: [#58](https://github.com/goober-swarm/goober-swarm/issues/58). | Marketing support is deliberately draft-only: no tag posts, publishes or buys anything, and a task has no ad account or budget. |

## Social {#social}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Social | ✅ Drafts kept within each platform's length limits (X 280, Threads 500, Bluesky 300, Mastodon 500, LinkedIn 3000, Instagram 2200), from the social template or any task. | ◐ Images or a GIF for a post, made locally with ImageMagick/ffmpeg (`@RUN`) and shown with `@SHOW`; a thread drafted as a set of files. | ✗ Posting or scheduling to a network: [#57](https://github.com/goober-swarm/goober-swarm/issues/57). | No connected social account and no posting tag; `@GIT` only touches the repo, and a task may not publish for real. |

## Blog {#blog}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Blog | ✅ Write and edit posts as Markdown or HTML, keep them in the repo, and preview them with `@SERVE` + `@SHOT`. | ◐ A static blog page in HTML/CSS, with its layout checked by `@SHOT` and its images prepared with `@RUN`. | ✗ Publishing or scheduling the post: [#57](https://github.com/goober-swarm/goober-swarm/issues/57). | There is no publish or schedule tool and no site account; the files are ready for you to publish yourself. |

## Design {#design}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Design | ✅ Build static HTML/CSS/JS interfaces; `@SERVE` a preview, `@SHOT` it (layout report + screenshot), then fix and repeat. Make, crop, convert images and GIFs with ImageMagick/ffmpeg via `@RUN` and show them with `@SHOW`. | ◐ Design judgement and a reusable design system: the tools give feedback (a11y and layout reports, screenshots), not taste. Tracked in [#53](https://github.com/goober-swarm/goober-swarm/issues/53). | ✗ Generating original images or artwork: [#52](https://github.com/goober-swarm/goober-swarm/issues/52). | `@SHOT` only sees a repo file or a local server, not a live design tool; `@RUN` has local converters, not an image-generation model. |

## Documents {#documents}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Documents | ✅ Write and edit text: Markdown, HTML, code, CSV, JSON and plain text with `@WRITE`/`@EDIT`, and read it back with `@READ`. | ◐ Simple tables as CSV or HTML; a printable HTML page; conversion between image formats. Office formats are not handled. | ✗ Reading or writing PDF, DOCX, XLSX and similar: [#50](https://github.com/goober-swarm/goober-swarm/issues/50). | The tool set has no office-document library or converter tag; only text files and image conversion are covered. |

## Email and calendar {#email-calendar}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Email and calendar | ✅ Draft an email, a reply or an agenda as text in a file. | ◐ Nothing is connected: no inbox, no calendar, no contacts. | ✗ Sending email, reading mail, creating calendar events or reminders: [#56](https://github.com/goober-swarm/goober-swarm/issues/56). | No `@EMAIL` or `@CALENDAR` tag in `TAG_LINES`; a task has no account or credentials, and nothing may be sent for real. |

## Personal assistant {#personal-assistant}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Personal assistant | ✅ Within one task: research something, draft a plan or a message, and leave files for you to review. | ◐ A conversation task keeps context while it stays open. | ✗ Reminders, scheduling across time, messaging you, and memory between tasks: [#49](https://github.com/goober-swarm/goober-swarm/issues/49). | Tasks have no persistent personal context and no scheduler, and there is no messaging account. |

## Research {#research}

| Use case | Works today | Partly | Not yet | Why |
|---|---|---|---|---|
| Research | ✅ Search with `@WEB`, read pages as markdown with `@FETCH`, read local sources with `@READ`, and write a cited summary with `@WRITE`; save notes in the repo with `@GIT`. | ◐ Pulling facts out of long pages by reading the fetched markdown, and comparing several sources; a quick screenshot of a page you serve locally. | ✗ Structured data extraction (typed tables or records from pages) and interactive browsing (clicking, logging in, filling forms): [#51](https://github.com/goober-swarm/goober-swarm/issues/51). | `@FETCH` renders a page but returns markdown and keeps no interactive session; `@SHOT` only targets a repo file or localhost, so it cannot drive a live site. |

## The gap in one line {#gaps}

The swarm is strong at producing and checking **local artifacts** (text, code, pages, images, screenshots), and weak
at **acting in the world** (publishing, sending, scheduling, buying, or driving another service's UI). The linked
issues above are where that changes; until then, a Goober drafts and you decide.
