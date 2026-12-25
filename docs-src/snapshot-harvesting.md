# Snapshot harvesting and conflict-safe application

**Status: partial implementation.** The repository now has a private immutable baseline store, identity-bound read-only planner/checker contracts, and immutable task-run binding records. Filesystem application, transaction recovery, and task/runtime lifecycle integration remain unimplemented. The planner, checker, and standalone copier remain disconnected from `goober_run`, `goober_serve`, and `RestrictedExecutor`.

## Security boundary

A task snapshot is untrusted after the sandbox has run. The task process may create, replace, rename, or delete arbitrary entries inside its private workspace. It may also alter files that look like manifests or metadata. Therefore:

- Only the orchestrator creates and retains the baseline record. Never accept a baseline, snapshot ID, digest, source path, destination path, or policy supplied by the model or task process.
- Bind the baseline to a cryptographically random snapshot ID, the orchestrator-selected repository identity, a source revision/lock identity, and a canonical manifest. Store it outside the task workspace in an orchestrator-owned directory inaccessible to the task.
- Treat every path and every byte read back from the task snapshot as hostile. A matching SHA-256 digest proves byte equality with a recorded value; it does not make a path safe or content trustworthy.
- Keep `.git`, orchestrator state, credentials, environment files, sockets, and other excluded data outside the task workspace. Git operations that need credentials remain a separate trusted integration.
- Do not use `WorkspaceManager._safe_path()` or ordinary `Path.resolve()` checks as the write primitive. Path validation followed by path-based open/replace is vulnerable to parent-component replacement and symlink races.

## Baseline record

The orchestrator should create a canonical, immutable baseline immediately after snapshot creation. For each regular file, record:

- normalized relative path;
- byte length and SHA-256 digest of the copied bytes;
- safe executable bit (not arbitrary mode bits);
- source file identity metadata for diagnostics only, not as the sole conflict check.

Also record the source repository identity, the active-repository selection generation or lock token, snapshot creation time, copier/policy version, and a digest over the canonical baseline serialization. The baseline must be persisted atomically outside the task snapshot. If it is missing, malformed, mismatched to the snapshot ID, or fails integrity validation, reject harvesting entirely.

Directories are structural, not independently writable objects. The baseline must still retain enough directory information to validate parent relationships and detect directory replacement. The snapshot copier's current file-only `entries` list is not yet a sufficient baseline format for a production harvester.

## Harvest and change planning

Harvesting must be a read-only phase that produces a proposed plan; it must not mutate the active repository.

1. Open the trusted snapshot root once, verify its recorded identity, and traverse using directory file descriptors with no-follow semantics.
2. Reject symlinks, hard-linked files, special objects, mount/device crossings, invalid names, excessive depth/count/size/path length, and any entry that cannot be safely opened and re-statted. Do not follow links even if they point back inside the snapshot.
3. Validate each relative path component independently. Reject absolute paths, empty components, `.`, `..`, NUL, separators inside a component, platform-specific alternate separators, reserved paths, and excluded credential/state names. Do not normalize an unsafe path into an allowed one.
4. Recompute file sizes and digests from bytes actually read. Ignore any manifest or digest written by the task.
5. Compare the harvested tree with the orchestrator-owned baseline to classify additions, modifications, and deletions. A missing baseline path is a proposed deletion; it is not permission to delete the corresponding live file.
6. Apply policy exclusions again at harvest time. The snapshot may have been modified after creation; creation-time filtering is not sufficient.
7. Emit a deterministic plan with per-path action, baseline digest, harvested digest, and validation result. The plan is advisory until the source workspace is revalidated.

Suggested initial limits should be no greater than the copier's configured limits. Enforce independent limits on total changed files, total bytes to write, path count, and directory creation. Fail the entire planning phase on any unsafe entry; do not silently skip suspicious entries and then present a partial plan as complete.

## Read-only planner milestone

`orchestrator/snapshot_harvest.py` now implements the first, read-only milestone. It accepts a caller-supplied baseline and a snapshot root, traverses the snapshot with directory FDs and no-follow opens, recomputes file sizes and SHA-256 digests, enforces the copier's bounded limits, and returns deterministic per-file `add`, `update`, and `delete` proposals. A changed executable bit is also treated as an update. Unsafe paths, excluded names present in the task tree, symlinks, hard links, special files, device crossings, and detected traversal races abort the whole plan.

The planner validates the shape, paths, count, and size bounds of baseline entries, but **does not authenticate their provenance**. The caller must supply an immutable orchestrator-owned baseline bound to a snapshot identity; there is no persistence or snapshot-ID binding implementation yet. The planner does not inspect the live repository, detect workspace conflicts, write files, create directories, or delete anything. Its output is advisory only. The module is not connected to `goober_run`, `goober_serve`, or `RestrictedExecutor`.

Unit tests are in `orchestrator/tests/test_snapshot_harvest.py`. They cover deterministic classifications, unchanged trees, executable-bit changes, nested paths, hostile filesystem entries, malformed baseline data, traversal paths, and configured limits. They have not been executed in this environment unless a matching CI run is recorded for the commit.


## Conflict detection

Before any write, compare each affected live target against the baseline:

- **Addition:** the target path must still be absent. If any file, directory, symlink, or other object now occupies it, report a conflict.
- **Modification:** the current target must still be a regular single-link file whose bytes match the baseline digest. If it is missing, is a different object type, or its digest differs, report a conflict.
- **Deletion:** the current target must still be a regular single-link file whose bytes match the baseline digest. Never recursively delete a directory. If the file changed or disappeared, report a conflict rather than deleting or treating it as success.
- **Parent directories:** every existing parent must be a real directory opened without following symlinks and must remain the same object throughout the operation. Do not create through a symlink or replace a parent directory.
- **Repository identity:** revalidate the active repository selection and source lock/revision. If the active repository changed or the lock expired, abort and require a fresh plan.

A clean Git worktree is not a substitute for these checks: user edits may be uncommitted, ignored, or untracked. Conversely, inode equality alone is not a content-conflict check. Digest and object-type checks are required; identity metadata can strengthen race detection.

If any path conflicts, the default is to apply none of the plan. Do not silently overwrite, merge, or choose the sandbox version. A future explicit conflict-resolution UI must show both versions and obtain user intent for each conflict; it must not accept free-form target paths or arbitrary filesystem operations.

## Read-only live-workspace conflict checker

`check_snapshot_plan_conflicts(workspace_root, baseline_record, plan, expected_snapshot_id=..., expected_workspace_id=...) implements the second read-only milestone. It validates the plan's exact record shape, ordering, unique paths, action semantics, and baseline digests before inspecting any live target. The workspace root is opened once; each existing parent is traversed relative to directory descriptors with no-follow semantics. Regular targets are opened without following links and compared by byte digest, size, and executable bit against the baseline. Additions conflict with any existing target. Missing parents are reported as clear for additions and as conflicts for updates/deletions; missing update/delete targets are conflicts. Existing non-regular or multiply-linked targets are reported as conflicts.

The checker never creates, writes, renames, or unlinks filesystem objects. Unsafe parent components, root replacement, target replacement during open/read, and detected directory identity changes fail closed. Results are deterministic and distinguish clear paths from expected conflicts. It validates the identity-bearing baseline record and requires the expected snapshot/workspace pair from trusted task state; plan metadata must match both before the workspace root is opened. The checker does not independently verify the store HMAC; the caller must supply the record returned by `SnapshotBaselineStore.load()`. It cannot guarantee a stable view while other processes mutate the workspace. It is not an applier or a lock: a future applier must re-open and revalidate every target immediately before each operation, under an orchestrator-owned repository lock. This checker does not establish batch atomicity.

The workspace root must be an absolute trusted path selected by the orchestrator, and the baseline must be immutable orchestrator-owned state. Do not pass a model-selected root, baseline, or plan. The checker validates plan structure and baseline relationships, but a caller must still ensure the plan is the output for the correct snapshot identity. No runtime integration has been added.

## Immutable snapshot baseline store

`orchestrator/snapshot_baseline.py` adds a standalone, immutable baseline store. The orchestrator creates a baseline record from the trusted manifest returned by the snapshot copier, and receives a random 256-bit hexadecimal `snapshot_id`. Each record is bound to that ID and to an orchestrator-selected opaque `workspace_id`; loading requires both values to match. Records are canonical JSON, sorted by path, created with exclusive/no-follow file creation, owner-only permissions, and fsync of the record and store directory. The store exposes create/load operations only; it has no update or delete API.

The store directory must be an absolute, orchestrator-owned directory with mode 0700 (or stricter), outside every task snapshot and inaccessible to task processes. Record and signing-key files must be regular, single-link, owner-only files. A per-store 256-bit HMAC key detects record tampering, malformed schemas, and accidental corruption. **This HMAC is not a defense against compromise of the orchestrator UID or anyone who can write the store directory**, because that principal can also replace the key. The security boundary is the private directory and its separation from task execution. Do not mount this directory or key into a task sandbox, browser, or extension.

Example trusted-caller flow:

```python
from snapshot_baseline import SnapshotBaselineStore

# copied["entries"] is the manifest from snapshot_repository(...).
with SnapshotBaselineStore("/var/lib/goober-orchestrator/baselines") as store:
    snapshot_id = store.create("workspace-opaque-id", copied["entries"])
    baseline = store.load(snapshot_id, "workspace-opaque-id")
    plan = plan_snapshot_changes(
        task_snapshot, baseline,
        expected_snapshot_id=snapshot_id,
        expected_workspace_id="workspace-opaque-id",
    )
    checked = check_snapshot_plan_conflicts(
        trusted_workspace_root, baseline, plan,
        expected_snapshot_id=snapshot_id,
        expected_workspace_id="workspace-opaque-id",
    )
    # Retain the identity pair with the plan in trusted task state.
```

The example illustrates API shape only; the store and task-run binding are not wired into the snapshot copier, task lifecycle, planner, conflict checker, or runtime. The planner requires independently supplied `expected_snapshot_id` and `expected_workspace_id` values from trusted task state, validates them against the loaded record, and copies both identities into its result. The conflict checker requires the loaded baseline record plus independently supplied expected IDs from trusted task state, and rejects plans whose identity pair differs before opening the workspace root. Cross-snapshot and cross-workspace rejection tests cover this contract. The store record remains trusted input: callers must obtain it through `SnapshotBaselineStore.load()` rather than constructing it from task/model data. Lifecycle/expiry policy remains follow-up work before an applier. The store validates baseline contents and provenance at the store boundary; it cannot prove that the original caller supplied the correct repository manifest.


## Task execution-generation binding

A baseline ID alone does not distinguish a resumed task execution from a prior run. `SnapshotBaselineStore.create_task_binding(task_id, snapshot_id, workspace_id)` therefore creates a fresh random 256-bit `task_run_id` for each task start or restart and persists an immutable HMAC-authenticated record binding that generation to the task, snapshot, and workspace. The orchestrator must persist the returned `task_run_id` in its trusted task record before starting workers.

On every load, call `load_task_binding(task_run_id, task_id, expected_task_run_id=...)`; the `expected_task_run_id` must come from the current trusted task record, not from a worker, plan, or model. A stale generation then fails even though its immutable audit record remains present. On restart, rotate the run ID and atomically persist the new current task record before resuming execution; never fall back to an old run ID if persistence fails.

This is a store/API primitive with adversarial unit tests, **not an integrated lifecycle guarantee yet**. The protocol/task persistence layer does not currently create, rotate, or check these bindings, and there is no runtime caller. Until that integration is implemented, no production task flow is protected against stale-generation replay. HMAC trust is limited to a private store directory not writable by task processes; it does not protect against compromise of the orchestrator UID.

## Application design (not implemented)

Only after the read-only planner and conflict checker have independent review should a separate trusted applier be considered.

- Re-open the repository root and walk every parent through directory FDs with `O_DIRECTORY | O_NOFOLLOW`; do not rely on a prior string-path validation.
- Stage replacement bytes in a private, orchestrator-owned directory on the same filesystem as the target. Create stage files exclusively, write with bounded loops, set only safe mode bits, fsync file contents, and verify the staged digest.
- For a new file, use no-replace semantics so an unexpected target cannot be overwritten. For an update, revalidate the old target immediately before atomic replacement. For a delete, unlink only the exact validated file entry through its parent directory FD.
- Create missing directories one component at a time with restrictive permissions and verify each opened directory identity. Do not permit a plan to replace an existing directory or create a symlink.
- Do not preserve owner/group, ACLs, xattrs, capabilities, setuid/setgid bits, timestamps, or arbitrary source permissions.
- Fsync affected parent directories after namespace changes. Clean up staging artifacts on every failure path.
- Atomic rename is atomic for one entry, not for a multi-file change set. A batch can partially apply if the process or machine stops between operations.

A production batch applier therefore needs a durable transaction journal outside the task snapshot, recording the validated plan, source identity, per-operation preconditions, staged content digests, and each completed operation. Recovery must be deterministic and fail closed if the observed filesystem does not match either the recorded pre-state or post-state. Do not claim all-or-nothing behavior until crash recovery and rollback have been tested under interruption at every operation boundary. If that cannot be delivered safely, keep application limited to one explicitly approved file at a time.

## Required test gates

Before any runtime integration, add adversarial tests covering:

- forged, missing, stale, cross-snapshot, and tampered baseline records;
- path traversal, alternate separators, NUL, reserved names, and secret exclusions;
- symlink swaps in every parent component between validation and open/rename/unlink;
- hard links, FIFOs, sockets, devices, mount crossings, and concurrent file/directory replacement;
- snapshot mutation during traversal and mutation after planning but before apply;
- add/update/delete conflicts, including ignored and untracked live files;
- destination appearing after an addition precheck and target changing after an update/delete precheck;
- quota exhaustion, short writes, fsync errors, disk-full conditions, process termination, and recovery after each journal transition;
- two concurrent plans targeting the same repository and active-repository switching during a plan;
- ensuring `.git`, `.goober`, database files, credentials, and excluded paths can never be changed.

The first two milestones are implemented as separate pure, read-only components: a bounded change planner and a descriptor-relative live-workspace conflict checker, each with synthetic temporary trees and adversarial unit tests. Filesystem application, transaction recovery, and command-runtime integration remain separate security reviews and must not be bundled into these milestones.

## Current implementation boundary

As of this design, `orchestrator/repo_snapshot.py` only copies a trusted source tree into a private directory and returns a file manifest. It does not authenticate/persist baselines, apply changes, or provide transactional rollback. The separate planner and conflict checker are read-only and are not runtime-integrated. `RestrictedExecutor` still requires an empty workspace, and neither `goober_run` nor `goober_serve` is connected to it. These limitations are intentional and remain open.


## Runtime integration inspection (2026-12-09)

The task lifecycle was inspected before wiring the execution-generation binding. The current runtime does **not** create a per-task repository snapshot:

- `SwarmOrchestrator._new_task()` creates a task record and saves it through `SwarmDB.save_task()`; it does not call `repo_snapshot.snapshot_repository` or create a baseline.
- `SwarmDB` stores task metadata in the SQLite `tasks.meta` JSON column. Its current `META_KEYS` does not include a task-run generation field.
- On process startup, `SwarmOrchestrator.__init__()` marks previously running tasks paused, re-queues open subtasks, and saves them. There is no generation rotation or binding verification.
- Worker messages carry task IDs and subtask IDs, but no execution-generation token. The worker dequeues and handles messages based on task status alone.
- `_handle_msg()` invokes the agent with the active repository as its working directory. The general `goober_run` and `goober_serve` command paths also operate on the active repository; neither receives a task-specific snapshot root.

Consequently, attaching `create_task_binding()` here today would require inventing a snapshot/workspace association or silently treating the live repository as a snapshot. Neither is safe. The binding API remains deliberately uncalled.

### Required integration sequence

1. Introduce a trusted task-snapshot creation step and persist its returned `snapshot_id` plus an orchestrator-selected `workspace_id` before any worker is queued. Snapshot creation failure must leave the task non-runnable.
2. Extend trusted SQLite task metadata with the current `task_run_id`, snapshot ID, and workspace ID. Persist the task-run binding and the current task record durably before workers can resume; a failed write must fail closed.
3. Carry the generation token in each queued message as orchestrator-only metadata. At dequeue and again after each awaited agent turn, compare it with the current trusted task record; discard stale messages/results before they can mutate task state or enqueue follow-up work.
4. On restart and every explicit resume/retry that begins a new execution generation, create a fresh binding and persist the new current generation before releasing parked messages or starting workers. Re-stamp released messages from current trusted state, never from their previous token.
5. Load the binding with the current task ID and independently persisted expected run ID at every snapshot access. Never accept these identifiers from a model, worker response, plan, or message body.
6. Add failure-injection tests for binding-store errors, SQLite persistence errors, restart/resume ordering, stale queued messages, stale in-flight responses, and generation rotation. Only then can the lifecycle be described as replay-protected.

This inspection changes no runtime behavior. Until the sequence above is implemented and tested, the existing task worker lifecycle has no task-generation replay protection, and snapshot planning remains disconnected from task execution.


## Trust-boundary blocker: shared orchestrator/task Unix identity (verified 2026-12-09)

> This describes 2026-12-09. Since #33 and #349 commands run as `goober-task` in the [command sandbox](command-sandbox.html) by
> default; the baseline store below is still not connected to it.

The baseline store's owner-only directory checks are **not currently a security boundary against task code** in this repository's deployed configuration:

- `scripts/provision.sh` writes `ai-orchestrator.service` with `User=aiuser` and `HOME=/home/aiuser`.
- The general `goober_run` path uses `asyncio.create_subprocess_shell` in the orchestrator process, without a sandbox, so the command runs with the orchestrator's Unix identity. The general `goober_serve` path also starts commands directly from that process.
- Until #36, `packer/cloud-init/user-data` gave `aiuser` a literal default password, password login and passwordless sudo. #36 removed all three (key-only SSH, no sudo for `aiuser`); the shared orchestrator/task identity below remains until #33.

Therefore a task command running as `aiuser` can access files owned by `aiuser` regardless of mode 0600/0700, including the baseline store and its HMAC key. HMAC verification does not help when the same principal can replace both the record and key. The current store documentation's phrase “inaccessible to task processes” describes a required future property, **not a property the current runtime enforces**.

There is a second prerequisite: `snapshot_repository()` explicitly requires the caller to quiesce source writes, but the task lifecycle does not hold a repository-wide lock or otherwise freeze the active repository while copying. Concurrent commands, user edits, active-repository switching, or another task can therefore invalidate the assumption that the copy represents one coherent source revision. Its metadata checks detect many races but do not provide a point-in-time filesystem snapshot.

### Required before production task snapshots

1. Establish a distinct, least-privileged task execution identity (or a demonstrably equivalent isolation boundary) that cannot read or write orchestrator state, the baseline directory/key, user credentials, or other tasks' snapshots. Merely changing file modes or creating another directory owned by `aiuser` is insufficient.
2. Remove shared/default SSH password access and broad passwordless sudo from the task identity; keep privileged operations behind a separately authenticated, narrowly scoped broker. Validate migration on a disposable VM before changing the operator recovery path.
3. Run all untrusted task commands, including read-only shortcuts and servers, inside the approved sandbox; authorization mode must never select a host-execution path.
4. Add an orchestrator-owned repository selection lock and a documented source consistency strategy for snapshot creation. Reject active-repository changes and concurrent writes during the copy, or snapshot from an immutable filesystem/revision with verified semantics.
5. Add adversarial tests proving task identity cannot open, replace, unlink, or chmod the baseline store/key or another task's snapshot, plus integration tests for lock contention, source mutation, and active-repository switching.

Until these conditions are met, do not connect task commands to the baseline store or claim that task snapshots, baseline HMACs, or task-run IDs provide production integrity or replay protection. The snapshot copier, baseline store, planner, conflict checker, and generation-binding API remain standalone primitives. The command sandbox and dedicated identity migration remain unimplemented.
