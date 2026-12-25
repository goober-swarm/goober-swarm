# The command sandbox

`goober_run`, `goober_serve` and the tests before every push run in this sandbox on a new install (#33, #349). A swarm from
before that keeps what it had, and the web app asks once whether to turn it on. For using it, see
[Running commands](concepts.html#sandbox).

## How it works {#how}

| Part | What it does |
|---|---|
| `task_sandbox.py` (the orchestrator, as `aiuser`) | Sends a copy of the repo, asks for the run, copies changed files back all at once or not at all |
| `task_runner.py` (`goober-task.service`, its own user) | Keeps a private copy per task and starts each command in bubblewrap. Root-owned, part of the VM image |
| `sandbox_inner.py` (inside) | Passes two things through: the proxy, and the port of a `goober_serve` server |
| `egress.py` | Decides where a connection may go |

A command gets the copy at `/workspace`, a private home, the system's `/usr` and `/etc` read-only, no capabilities, a
system-call filter, and its own memory, CPU and process limits. It gets no `.git`, `.env*`, keys, logins or environment
variables of the orchestrator. If any of this can't be set up, the command fails: nothing runs outside instead.

**Network.** The sandbox has none of its own. Its only way out is a proxy that knows which sites this one command may
reach, on ports 80 and 443. A site that isn't on the list is refused before its name is looked up. Private addresses, the
VM's own ports and the host are refused even for an allowed name.

**The test gates.** The commit is cloned as before, by the orchestrator. Compiling and testing it then happens in a fresh
sandbox copy. `cargo` keeps its downloads and build cache between gates of the same repo, because a build from nothing
takes longer than a gate may; the source files are replaced each time.

**Is it working?** `./vm.sh ssh 'python3 /mnt/orchestrator/check_sandbox.py'` tries it for real in your VM and says what held.
After an update that changes the sandbox, `./vm.sh rebuild` first: its service is part of the image.

## What it doesn't stop {#limits}

- The AI CLIs themselves, git and the orchestrator still run as `aiuser`, outside the sandbox (#347, #351).
- An allowed site can be misused: whoever can upload to it can carry the repo's code out.
- `/etc` of the VM can be read.
- It shares the VM's kernel. A hole in the kernel is a hole in the sandbox; the VM is the wall behind it.
- `*` as an allowed site means every public address, on every port.

## The original design

**This is the design from before the sandbox was built, kept for its reasons.** Where it says "currently", it means then:
read the sections above for what the code does now.

### Security objective

Treat repository code, build scripts, package lifecycle hooks, test fixtures, and server processes as hostile. A command may read and write only an isolated task snapshot, use explicitly supplied non-secret inputs, consume bounded resources, and produce bounded output. It must not inherit orchestrator credentials or access the host, other tasks, browser state, service sockets, or the public network by default.

Approval remains a separate authorization decision. It does not replace containment.

### Required execution contract

The orchestrator should submit a structured request to a local execution service; the model must never select host paths, Bubblewrap options, environment variables, mount points, cgroup paths, or executable policy.

Request fields:
- task ID and subtask ID, resolved by the orchestrator (not accepted as filesystem paths);
- operation kind: one-shot command or development server;
- command text, treated as untrusted shell input;
- requested listen port for a server, allocated and validated by the orchestrator;
- bounded timeout and output policy selected from server-side policy, not model input.

The service resolves the active repository for that task, snapshots it, constructs a manifest-validated executor, and returns a bounded result. Unknown task state, missing image configuration, failed validation, unavailable cgroup delegation, Bubblewrap/seccomp failure, or cleanup failure must fail closed.

### Repository snapshot and change handling

Do **not** bind the live workspace or the user's home directory into the sandbox. The live tree contains `.git` metadata, remotes, possible credential helpers, hidden orchestrator state, and may contain symlinks. The existing `WorkspaceManager._safe_path` protects orchestrator file operations; it is not a security boundary for a process given a host directory mount.

For each execution:
1. Create a fresh private snapshot from the task's active repository using a no-follow traversal. Reject or safely materialize symlinks; never copy a symlink that can resolve outside the snapshot. Exclude `.git`, `.goober`, `.env*`, swarm databases, credential files, sockets, device nodes, and other explicitly denied paths. Define the denylist centrally and test it.
2. Mount only that snapshot at `/workspace`, writable for the command, with the sandbox rootfs read-only. Do not mount the host workspace, home, orchestrator source tree, Docker/Podman sockets, SSH agent, browser profile, or service credentials.
3. Keep the snapshot private to the task. Serialize conflicting executions for the same task or use immutable input revisions; never allow one task to observe another task's in-progress files.
4. After the process exits, harvest changes through a trusted host-side copier. Validate every path component without following symlinks, enforce file-count/size limits, reject special files and unsafe symlinks, and detect conflicts against the source revision. Apply only validated changes atomically. If validation or cleanup fails, do not partially publish the snapshot; retain it for operator diagnosis under a bounded retention policy.
5. Keep Git operations that need credentials in the trusted orchestrator integration, not in the command sandbox. If commands need repository metadata, provide a minimal sanitized read-only view with no remotes, hooks, credential helpers, or config includes; otherwise omit `.git` and document the limitation.

#### Apply transaction semantics

The phrase "apply atomically" is a hard requirement, not a claim that a sequence of ordinary file renames is a multi-file transaction. A rename is atomic for one directory entry; a set of renames, writes, and deletions is not atomic as a group, and a process or host crash can leave a partially published tree.

Before implementing apply, choose and test one explicit publication model:

- **Generation switch (preferred where the workspace layout permits it):** construct a complete new workspace generation on the same filesystem, validate it, flush file contents and required directory metadata, then atomically switch one trusted workspace-generation reference. All readers and writers must resolve that reference consistently; do not silently retain writable handles into an old generation.
- **Recoverable journal (only where a generation switch is not practical):** persist a transaction record and durable rollback material before the first live mutation. Record each intended replacement/deletion and its expected prior identity. Apply under a workspace-wide lock, fsync the required files/directories, and mark the transaction committed only after all operations complete. On startup, reconcile any incomplete transaction before allowing another apply. If recovery cannot prove a single consistent outcome, stop and require operator intervention.

In either model, acquire the same trusted workspace lock used by snapshot/revision coordination; validate the entire proposed change set before publication; stage replacement files on the destination filesystem; and revalidate the workspace root, every parent component, and every target's expected identity/content immediately before mutation. Resolve paths component-by-component relative to trusted directory descriptors with no-follow semantics. Reject symlinked parents, special files, hard links where unsupported, mount/device changes, duplicate or ancestor/descendant-conflicting paths, and any target whose identity changed since conflict checking. Do not rely on an earlier read-only conflict-check result as a commit authorization.

A normal multi-file sequence of per-file atomic renames must not be described as all-or-nothing. If neither a generation switch nor a tested crash-recoverable journal is available, do not publish a multi-file plan; fail closed. Define how external editors, file watchers, and concurrent Goober tasks participate in the lock/revision protocol before rollout.

The first implementation should prefer correctness and isolation over speed. Snapshot copying can be optimized only after adversarial path and race tests exist.

### Process and network isolation

- Use the existing manifest-gated `RestrictedExecutor.from_manifest` path only after the image is independently built, pinned, and validated. It currently requires an empty temporary workspace and therefore needs a carefully reviewed extension for a supplied snapshot; do not weaken that empty-workspace guard in place.
- Preserve user, PID, IPC, UTS, network, and cgroup namespace isolation, capability dropping, seccomp, per-sandbox cgroup-v2 limits, rlimits, bounded output, timeout, and deterministic cleanup. Missing enforcement is an error, not a fallback.
- Default to no network namespace connectivity. If a future use case needs package downloads or a dev-server port, add a separate narrow broker/proxy capability with destination and port policy; do not share the host network namespace.
- Give commands a minimal fixed environment (`PATH`, `HOME` inside sandbox, locale, and only the allocated `PORT` for servers). Never forward the orchestrator environment or secret-bearing variables.
- Enforce one global concurrency limit and per-task limits. A server consumes a slot and its cgroup for its entire lifetime; stop it on task completion, cancellation, timeout, restart, and orchestrator shutdown. Cleanup must kill the cgroup, wait for it to empty, and remove it.
- Store server logs outside the sandbox in bounded files, redact before any model-visible return, and never trust log contents as instructions.

### `goober_run` and `goober_serve` integration

Replace both direct `asyncio.create_subprocess_shell` call sites with one shared execution-service API:
- `run(request)` returns bounded status, exit code, and sanitized output.
- `start_server(request)` returns a server handle only after the sandbox process is confirmed alive and the allocated port is reachable through the explicitly permitted local path.
- `stop_server(handle)` terminates the sandbox cgroup, not only the direct process group.
- `stop_task(task_id)` and shutdown cleanup terminate all associated server cgroups.

Keep `run_mode` authorization checks before dispatch. The `off` mode rejects; `ask` creates an approval request; `all` skips the prompt but never skips sandboxing. The existing "safe read-only" shortcut must also execute inside the sandbox. It is not safe to leave any command path running directly on the host.

Do not expose a generic host-shell API to models. The shell is acceptable only inside the constrained snapshot and namespace. Host-side operations remain typed, fixed operations owned by trusted code.

### Port and browser interaction

The current browser runs outside the command sandbox and can reach guest loopback services. A server must not gain access to the host network just because the browser needs to view it. Use a narrowly scoped relay from the trusted orchestrator/browser boundary to one allocated server port; never share the network namespace or expose arbitrary host ports. Validate task ownership and server handle on every relay request. Until that relay exists, keep `goober_serve` disabled when the isolated network model cannot support it.

### Acceptance tests before rollout

- Snapshot excludes `.git`, hidden state, environment files, sockets, symlink escapes, and special files.
- Symlink races, hard links, path traversal, Unicode paths, and replacement/rename attacks cannot escape the snapshot or overwrite host paths during harvest.
- A command cannot read host home, service credentials, SSH agent, browser profile, orchestrator source, another task, or host processes.
- Network is unavailable by default; DNS, loopback, IPv4, IPv6, and raw-socket probes cannot reach host or external services.
- Shell metacharacters and command substitution remain inside the sandbox; executable allowlists and seccomp remain enforced.
- Timeout, cancellation, task finish, server crash, orchestrator restart, output overflow, cgroup saturation, and cleanup errors all leave no surviving process or cgroup.
- Concurrent tasks cannot see or overwrite each other's snapshots; conflicting harvests fail without partial writes.
- User approval and Always-allow preferences never bypass isolation.
- Model-visible output and server logs are bounded and pass through the existing secret-redaction path.
- A disposable VM integration test proves the actual provisioned kernel, Bubblewrap, seccomp, cgroup delegation, and browser relay behavior. Unit tests alone are insufficient.

### Delivery sequence

1. Build the snapshot copier and adversarial tests as a standalone module; do not connect it to execution yet.
2. Extend the executor through a new explicit API for a pre-created private snapshot, preserving the existing empty-workspace fixture API and tests.
3. Add a one-shot `goober_run` integration behind a disabled-by-default feature flag; prove fail-closed behavior on a disposable VM.
4. Add lifecycle-managed `goober_serve` and a port relay only after cgroup ownership, cancellation, restart, and browser access tests pass.
5. Enable by default only after an independent security review and live disposable-VM validation.

No part of this proposal is implemented by this document.


### Unix identity and privilege boundary

**Status: required architecture, not implemented.** The current VM does not have a separate task execution identity. Provisioning creates `aiuser` with passwordless sudo and a literal default password, enables password authentication, and configures the orchestrator and shared Chrome service to run as `aiuser`. The orchestrator is started from the writable host-backed `/mnt/orchestrator` 9p mount. The general `goober_run` and `goober_serve` command paths launch child commands directly from the orchestrator process. Consequently, owner-only permissions on orchestrator files, CLI state, browser data, or a future baseline store do not isolate task code running under that same UID.

Do not attempt to solve this by changing only the systemd `User=` field or by adding a nominal task account while continuing to expose the live workspace or orchestrator-owned paths. The identity boundary must be designed together with snapshot mounts, cgroup ownership, service sockets, and recovery.

#### Intended principals

Use distinct principals with narrowly defined responsibilities:

- **Operator / orchestrator principal:** owns the orchestrator service, task metadata, baseline store and HMAC key, trusted workspace selection, approvals, and orchestration credentials. It may retain explicitly controlled administrative capability during the migration; that capability must never be inherited by task processes.
- **Task execution principal:** a dedicated non-login account (initially a single `goober-task` identity is a possible deployment step; per-task UIDs provide stronger separation where operationally practical). It has no password, SSH access, sudo rights, supplementary groups granting access to operator data, or reusable home-directory credentials. It receives only a private task snapshot and a minimal fixed environment.
- **Browser principal:** must not share a writable Chrome profile, DevTools endpoint, or browser credential store with untrusted task execution. Browser access should be mediated by an authenticated, task-scoped relay or broker; do not grant the task UID access to the Chrome debugging socket or shared profile.
- **Deployment / privileged-operation broker:** any future privileged host or remote operation is a separate, narrow authenticated service. It accepts closed structured operations, not arbitrary shell commands. Task processes cannot access its credentials or control socket.

These are logical trust boundaries as well as Unix account names. Separate UIDs alone are insufficient if groups, writable parent directories, inherited file descriptors, environment variables, procfs visibility, or service sockets reconnect the principals.

#### Required task launch sequence

1. The trusted orchestrator resolves the task and active repository, obtains a consistent source snapshot under an orchestrator-owned lock/revision strategy, and creates a private per-task workspace. It does not hand the task process the live repository, `/mnt/orchestrator`, `/home/aiuser`, or any parent directory from which those paths can be traversed.
2. The trusted launcher creates and configures the task cgroup while it still has the authority needed to do so. It then starts the sandbox through the existing fail-closed namespace, Bubblewrap, seccomp, rlimit, and cgroup path, dropping to the task identity before untrusted code runs. The task UID must not be able to write the cgroup parent, move processes between sibling cgroups, or weaken limits.
3. The sandbox receives only the private snapshot at `/workspace`, a read-only minimal root filesystem, a task-private temporary home, and an allowlisted non-secret environment. It receives no operator home, source mount, credential file, baseline store/key, database, SSH agent, browser profile, host socket, or inherited privileged descriptor.
4. The task process and every descendant remain in the task cgroup and namespaces. Cancellation, timeout, task completion, orchestrator restart, and shutdown terminate the cgroup and verify it is empty before releasing the workspace.
5. The trusted orchestrator validates harvested changes and applies them through a separate host-side transaction. The task UID never receives direct write access to the live repository or the baseline store.

#### Filesystem and process access requirements

- The task account has no membership in `aiuser`'s groups and cannot traverse or read `/home/aiuser`, `.config`, `.local`, `.ssh`, the Chrome profile, CLI login state, service databases, orchestrator source, or secret directories.
- The task account cannot read or replace the baseline HMAC key or records, task metadata, approval state, other tasks' snapshots, or broker credentials. Parent directories must deny traversal; file mode bits alone are not enough if a parent or shared group remains accessible.
- The task account cannot access `/mnt/orchestrator` or the host's writable 9p source mount, including through alternate bind mounts or inherited file descriptors. Only the trusted snapshot copier may read the source tree.
- The task account has no sudo, setuid helper, writable system path, device access, host namespace handle, Docker/Podman socket, SSH agent, or capability to ptrace or signal the orchestrator and sibling tasks.
- Review `/proc` exposure and ptrace policy so task code cannot inspect orchestrator environment, file descriptors, or sibling processes. Validate the actual kernel and namespace configuration rather than assuming a UID switch provides this protection.
- Do not share a writable home directory or credential cache between task and operator principals. A task-private `HOME` must be created with restrictive ownership and removed under bounded cleanup policy.

#### Cgroup and systemd ownership

The current orchestrator systemd unit delegates cgroup-v2 CPU, memory, and PID controllers to the service. The migration must preserve the trusted launcher's ability to create and manage task cgroups while preventing the task UID from managing the delegated hierarchy. Create/configure each task cgroup before dropping privileges, or introduce a narrowly scoped cgroup manager with a fixed API. Never expose the delegated cgroup directory or writable controller files to task code. Confirm that the launcher can attach the child before exec, descendants inherit the intended cgroup, limits remain effective, and cleanup can kill and reap the full process tree. A configuration that merely changes the child UID but breaks cgroup attachment is not an acceptable fallback.

#### Operator SSH and default-credential migration

The current cloud-init configuration provisions `aiuser` with a literal password, leaves password authentication enabled, and grants passwordless sudo. This is a separate operator-access risk; it must not be copied to the task account or repurposed as a broker credential.

Before changing operator SSH or sudo policy, define and test a recovery path on a disposable VM: unique operator authentication, host identity enrollment and pinned host keys, console or other break-glass access, and a verified rollback if provisioning or network access fails. Remove shared/default password authentication only as part of that tested migration. Keep administrative capability limited to the trusted operator or a separately authenticated broker; the task identity never receives it. Do not make an unvalidated cloud-init change that could lock out the only operator.

#### Browser and auxiliary service separation

Chrome currently runs as `aiuser`, uses `/home/aiuser/.chrome-shared`, and exposes its DevTools endpoint on guest loopback. The orchestrator and several user CLIs also run as `aiuser`. A task UID must not be able to inspect or control this browser merely because the endpoint is loopback-only. Before enabling task execution, either move browser state and service ownership behind a separate broker boundary or prove that only the trusted orchestrator can access the debugging interface and profile. Apply the same review to Tailscale operator privileges, the Goober link daemon, CLI configuration, Unix sockets, and any service running under the operator UID.

#### Acceptance tests for the identity migration

Run these as the actual task UID inside the provisioned disposable VM, not as unit-test mocks:

- Attempts to read operator home, `/mnt/orchestrator`, CLI state, Chrome data, task database, baseline records/key, SSH material, broker sockets, and another task's snapshot are denied.
- Attempts to write or replace those paths, traverse protected parent directories, use symlink/hard-link tricks, or access inherited file descriptors are denied.
- The task cannot sudo, use privileged helpers, ptrace or signal the orchestrator/sibling tasks, inspect their environment or descriptors through `/proc`, or alter cgroup controls.
- The trusted launcher can still create a private snapshot, attach the child to its cgroup before exec, enforce resource limits, harvest validated output, and reliably kill all descendants.
- The task cannot reach Chrome's DevTools endpoint/profile or any privileged service socket; only the approved task-scoped relay works.
- No task credentials or operator secrets appear in the task environment, process arguments, logs, output, or snapshot.
- Provisioning, service restart, task cancellation, host reboot, and operator recovery all work without sharing task and operator identities.

Do not wire snapshot baselines or change `goober_run`/`goober_serve` to use them until these tests pass and the separate command-sandbox integration gates above are met. The current shared-UID runtime remains an explicit blocker; this section is a migration design, not evidence that the identity boundary exists.
