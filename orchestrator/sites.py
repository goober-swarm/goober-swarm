"""What a site probably is, for the questions about sites the swarm was stopped from reaching (#361).

SERVICES are allowed by default, on top of egress.BASE_SITES. They live here because the orchestrator sends the list to the
proxy: a `git pull` is enough, while egress.py is part of the VM image. KNOWN gives a refused site a label and a suggestion.
Names only: nobody looks at the site itself, and a label is a hint, not a check."""
from typing import Dict, Iterable, Optional

# The installed AI tools' own services, read from the pinned releases (scripts/pins)
SERVICES = (
    "ai-gateway.kilo.ai", "auto-routing.kiloapps.io", "events.kiloapps.io",   # Kilo: model requests, its "auto" model, live events
    "api.opencode.ai", "models.opencode.ai",
    "static.ampcode.com",
)

DENY, ONCE, ALWAYS = "deny", "once", "always"
# kind: (suggestion, what a yes would mean)
KINDS = {
    "tracking": (DENY, "It only gets usage data. The swarm works the same without it."),
    "drop": (DENY, "Anyone can receive or share data there, so a tricked Goober could send your code or keys to it."),
    "ai": (ALWAYS, "An AI tool in the swarm needs it to work."),
    "code": (ONCE, "It offers public code and downloads. What is downloaded can hold instructions from a stranger."),
    "docs": (ONCE, "It offers documentation to read."),
}
_ = lambda kind, what, *names: {n: (kind, what) for n in names}
KNOWN: Dict[str, tuple] = {
    **_("tracking", "usage statistics of GitHub's command line tool", "cafe.github.com"),
    **_("tracking", "usage statistics of GitHub", "collector.github.com", "copilot-telemetry.githubusercontent.com"),
    **_("tracking", "PostHog, usage tracking", "*.posthog.com"),
    **_("tracking", "session data that Kilo's tool sends home", "supermassive-black-hole.kiloapps.io", "ingest.kilosessions.ai"),
    **_("tracking", "Sentry, crash reports", "*.sentry.io"),
    **_("tracking", "Datadog, usage and crash reports", "*.datadoghq.com", "browser-intake-us5-datadoghq.com", "*.datadoghq.eu"),
    **_("tracking", "Statsig, usage tracking and feature tests", "*.statsig.com", "statsigapi.net", "featureassets.org", "prodregistryv2.org"),
    **_("tracking", "Microsoft's feature tests", "default.exp-tas.com"),
    **_("tracking", "usage tracking", "*.segment.io", "*.segment.com", "*.mixpanel.com", "*.amplitude.com", "*.launchdarkly.com", "*.honeycomb.io",
        "*.bugsnag.com", "*.rollbar.com", "*.newrelic.com", "*.nr-data.net", "*.hotjar.com", "*.clarity.ms", "telemetry.googleapis.com"),
    **_("tracking", "Google's page statistics and ads", "*.google-analytics.com", "*.googletagmanager.com", "*.doubleclick.net", "*.googlesyndication.com"),
    **_("drop", "a place to paste text", "pastebin.com", "*.pastebin.com", "paste.rs", "dpaste.com", "dpaste.org", "hastebin.com", "0x0.st", "termbin.com",
        "ix.io", "sprunge.us", "rentry.co", "gist.github.com"),
    **_("drop", "a place to send files", "transfer.sh", "file.io", "gofile.io", "*.gofile.io", "catbox.moe", "*.catbox.moe", "bashupload.com", "temp.sh"),
    **_("drop", "a place that collects requests", "webhook.site", "*.webhook.site", "*.requestbin.net", "*.pipedream.net", "*.beeceptor.com",
        "*.oast.fun", "*.oast.pro", "*.oast.live", "*.interact.sh", "hookb.in", "requestcatcher.com", "*.requestcatcher.com"),
    **_("drop", "a tunnel to somebody's computer", "*.ngrok.io", "*.ngrok.app", "*.ngrok-free.app", "*.trycloudflare.com", "*.loca.lt", "*.serveo.net"),
    **_("drop", "messages to a chat", "discord.com", "discordapp.com", "hooks.slack.com"),
    **_("ai", "a model provider", "api.deepseek.com", "api.together.xyz", "api.fireworks.ai", "api.perplexity.ai", "api.cohere.com", "api.moonshot.ai"),
    **_("code", "GitHub", "github.com", "api.github.com", "codeload.github.com",
        "raw.githubusercontent.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"),
    **_("code", "public code", "gitlab.com", "bitbucket.org", "codeberg.org", "git.sr.ht"),
    **_("code", "a package registry", "pypi.org", "files.pythonhosted.org", "registry.npmjs.org", "registry.yarnpkg.com", "crates.io", "static.crates.io",
        "index.crates.io", "proxy.golang.org", "rubygems.org", "repo1.maven.org", "repo.maven.apache.org", "api.nuget.org"),
    **_("code", "system packages", "archive.ubuntu.com", "security.ubuntu.com", "ports.ubuntu.com", "deb.debian.org", "dl-cdn.alpinelinux.org", "deb.nodesource.com"),
    **_("code", "container images", "registry-1.docker.io", "auth.docker.io", "ghcr.io", "quay.io"),
    **_("code", "programs to download", "nodejs.org", "static.rust-lang.org", "sh.rustup.rs", "astral.sh", "go.dev", "dl.google.com", "huggingface.co",
        "cdn.jsdelivr.net", "unpkg.com", "cdnjs.cloudflare.com", "esm.sh"),
    **_("docs", "documentation", "docs.python.org", "developer.mozilla.org", "docs.rs", "doc.rust-lang.org", "pkg.go.dev", "docs.github.com", "cli.github.com",
        "nodejs.org", "react.dev", "vuejs.org", "*.readthedocs.io", "*.readthedocs.org", "stackoverflow.com", "*.stackexchange.com", "*.wikipedia.org",
        "www.w3.org", "learn.microsoft.com", "code.claude.com", "docs.anthropic.com", "developers.openai.com", "docs.x.ai", "kilo.ai"),
}
TRACKING_WORDS = {"telemetry", "analytics", "metrics", "tracking", "tracker", "stats", "collector", "beacon", "sentry", "crashlytics", "events"}


def _known(host: str) -> Optional[tuple]:
    parts = host.split(".")
    for name in (host, *("*." + ".".join(parts[i:]) for i in range(1, len(parts)))):
        if name in KNOWN: return KNOWN[name]
    return ("tracking", KNOWN["*." + host][1]) if "*." + host in KNOWN and KNOWN["*." + host][0] == "tracking" else None


def tracking(host: str) -> bool:
    """A known tracker: refused without a question, unless the person wants to be asked about everything."""
    return (_known(host) or ("",))[0] == "tracking"


def about(host: str) -> dict:
    """{kind, what, suggest, means}: what the site probably is, what we'd answer ("" when we don't know), and why."""
    host = host.lower()
    if k := _known(host): return {"kind": k[0], "what": k[1], "suggest": KINDS[k[0]][0], "means": KINDS[k[0]][1]}
    if any(p.startswith("xn--") for p in host.split(".")):
        return {"kind": "odd", "what": "a name with letters that can look like another site's", "suggest": DENY, "means": "Such names are used to imitate known sites."}
    if set(host.replace("-", ".").split(".")[:-1]) & TRACKING_WORDS:
        return {"kind": "maybe", "what": "probably usage tracking, going by its name", "suggest": DENY, "means": KINDS["tracking"][1]}
    return {"kind": "", "what": "not a site I know", "suggest": "", "means": "Say yes only if it fits the task."}


def names(kind: str) -> Iterable[str]: return [n for n, k in KNOWN.items() if k[0] == kind]
