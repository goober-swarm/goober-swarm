# Repository snapshot copier

`orchestrator/repo_snapshot.py` provides a standalone, fail-closed copier for a trusted repository directory. It is intentionally **not connected** to `goober_run`, `goober_serve`, `RestrictedExecutor`, or any command-launch path.

## Trust boundary

The caller must resolve and select the active repository using trusted orchestrator state. The caller must also provide an absolute, trusted destination parent writable only by the orchestrator. Neither path may come from model-controlled arguments. The copier rejects a symlink root or destination parent and creates a fresh mode-0700 snapshot directory beneath that parent.

Traversal uses directory file descriptors and `O_NOFOLLOW`; it never follows symlinks. It rejects special filesystem objects, files with multiple hard links, and entries crossing the source root's device boundary. Files are copied into newly created independent inodes. Source metadata is checked before and after reads and directory traversal; detected changes abort and remove the incomplete snapshot.

## Exclusions

The copier omits `.git`, `.goober`, `.goober_swarm.db`, `.env` and `.env.*`, and common credential locations such as `.ssh`, `.aws`, `.azure`, `.kube`, `.gnupg`, `.netrc`, `.npmrc`, `.docker`, `.terraform`, Git credential files, common SSH private-key names, PEM/key/P12/PFX files, and service-account JSON files. These filename-based exclusions are conservative but incomplete; arbitrary secrets can still be stored under ordinary filenames. This is not a proof that arbitrary project files contain no secrets. A future integration must add an explicit policy review and should allow project-specific exclusions.

## Limits and output

Defaults: 10,000 files, 8 MiB per file, 64 MiB total file content, 32 directory levels, and 1,024 encoded bytes per relative path. Limits can be lowered or raised by a trusted caller. Each copied file is mode 0600, or 0700 if its source had any execute bit; directories are mode 0700. Ownership and timestamps are not preserved. The returned manifest lists relative paths, byte sizes, SHA-256 digests, and executable status.

The copier fails closed and removes the newly created destination if traversal, validation, copying, or metadata checks fail. It does not provide a filesystem-level point-in-time snapshot: callers must quiesce repository writes during copying. Metadata checks detect ordinary concurrent changes but cannot guarantee consistency against a hostile process that can manipulate the source tree concurrently. A later integration should coordinate a repository lock or use an immutable source snapshot.

## Harvesting and applying task changes

The separate [snapshot harvesting design](snapshot-harvesting.md) specifies orchestrator-owned baselines, hostile-tree validation, add/update/delete planning, live-workspace conflict checks, and requirements for a future descriptor-relative applier. It is design-only: no harvesting or application code exists, and the copier remains disconnected from command execution.

## Required next steps before integration

- Independent security review of fd-relative traversal, race behavior, exclusions, and source consistency.
- Expand exclusions based on actual workspace/application data and add policy tests.
- Integrate only through a trusted execution service that owns snapshot creation, lifetime, conflict detection, and safe harvesting.
- Keep `.git` and credentials outside the task sandbox; Git operations requiring credentials must remain a separate trusted integration.
- Keep `goober_run` and `goober_serve` disconnected until end-to-end containment, cleanup, conflict, and adversarial tests are complete.
