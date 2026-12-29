# Verified installation on macOS

Use a reviewed, trusted clone with Python 3.10+ and Git. Check [existing installations](#existing-installations) first. Start in the clone. The local install is an explicit decision to trust that bootstrap and commit. Inspect both before running it. Check the working diff, including the bootstrap itself. Install reads the committed Git blobs, ignoring working changes.

```sh
git status --short
python3 scripts/bundle.py --commit HEAD
python3 -I -B scripts/release.py install
root="$HOME/.local/share/dock108-releases"
python3 -I -B "$root/update.py" status
python3 -I -B "$root/update.py" enable
```

The default entry for a fresh install is `~/.agents/skills/dock108-engineering`. A normal install expects a qualified main commit. For an explicitly trusted local review build pass `--review-pr NUMBER` so older upstream releases cannot replace it before that PR lands.

Start a fresh session. Confirm one `$dock108-engineering` entry and resolve its physical path once for the assignment. Installed versions under `versions/COMMIT` are read-only. Keep older versions while assignments use them. The skill link follows `current/bundle`. Status verifies all installed files and displays the active and previous revision and SHA-256, hold state, original entry and scheduler registration. Compare the digest with the exported distribution.

## Existing installations

Check both `~/.agents/skills` and `~/.codex/skills` for `dock108-engineering` and the former `cleanup-harness` directory before installing. Keep one copy of the skill.

- **Already managed by the updater.** Use the installed bootstrap's `status` and `check` commands. It keeps its recorded link, including the old path. Rollback restores the selected version's own skill name. Do not install again alongside it.
- **Linked clone or manual copy.** Update the existing clone or refresh the copy in place. Preserve local changes. If switching to the verified installer, it reuses a single existing symlink and records its target for uninstall. To retain a clean linked checkout's HEAD as the first rollback version, pass `--previous /absolute/path/to/checkout`. The installer refuses to replace a real directory.
- **Chained links.** If the entry in `.agents/skills` points directly by absolute path to the same name in `.codex/skills`, select the inner link explicitly, for example `--link "$HOME/.codex/skills/cleanup-harness"`. Independent or conflicting entries must be reconciled before installing.

After updating, change explicit `$cleanup-harness` invocations in your own instructions to `$dock108-engineering`. The name comes from [SKILL.md](../SKILL.md). The old name is no longer a separately registered skill. Existing [harness.md](../harness.md) file references and “run the cleanup harness” requests still lead to the same guidance. If discovery fails, open the installed `SKILL.md` directly.

## Operation and recovery

Run `python3 -I -B "$HOME/.local/share/dock108-releases/update.py" ACTION` with one action.

| Action | Effect |
| --- | --- |
| status | Inspect identity, integrity and scheduler. Check `update.log` beside the bootstrap for recent automatic results. |
| enable / disable | Load or remove the per-user macOS LaunchAgent. It checks on load and every six hours while available in the login session. No engineering tasks are scheduled. |
| check | Try one qualified update now. A hold applies here too. Offline, busy or missing evidence leaves the previous version in place. |
| pause or pin | Hold the current version. |
| rollback | Verify the retained previous version, switch back and pause atomically. |
| resume | Lift the hold. Use check for an immediate retry. Enable separately if disabled. |
| uninstall | Remove the agent and restore the former link or remove the managed entry. Retain version directories for in-flight work. |

Inspect launchd with `launchctl print "gui/$(id -u)/dev.dock108.engineering.update"`. After moving Python, disable and re-enable with a working interpreter. If a check was interrupted, inspect status and retry. Staging remnants cannot become active on their own. If status identifies damage, roll back to an intact version or uninstall and re-install from a trusted clone after moving the old state directory aside. Preserve any original checkout needed for restoration. Update the trusted bootstrap itself only by reviewing and reinstalling it explicitly.

## Trust and distribution

The separate bootstrap reads public GitHub metadata without credentials. It checks the pinned repository, owner and main, the unique exact squash result of a PR merged by the owner, effective required check, Validate workflow ID and file, push event and latest successful validate job for that SHA. It rejects PR test merges, direct pushes, older commits, ambiguous records and changed requirements. A changed trust contract needs a reviewed bootstrap. It fetches the main Git objects into an isolated bare repository, checks the SHA again and reads raw regular blobs. It never unpacks archives, follows checkout links or runs downloaded helpers to authorize an update.

[distribution.txt](../distribution.txt) lists the complete exported Git file set. File paths, bytes and executable bits determine identity. A nonblocking exclusive lock covers staging, verification and atomic selection of a version with its rollback and hold state. Updates cannot edit personal instructions, private policy, hooks or the bootstrap. Filesystem permissions protect against accidental editing by ordinary tools. The scheme trusts the local user, operating system, Git, Python and GitHub. It cannot protect against a compromised account or host.
