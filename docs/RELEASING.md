# Releasing Agent Loop

This checklist is for maintainers preparing a public release. It deliberately
keeps real provider calls separate from deterministic CI.

## Before tagging

1. Review the working tree and remove generated `build/`, `dist/`, local
   `.agent-loop/` state, smoke transcripts, and credentials.
2. Run `make check` on Python 3.11 or newer.
3. Run `make build` from a clean generated build directory.
4. Install the wheel into a fresh virtual environment and verify:

   ```bash
   agent-loop --version
   agent-loop --help
   agent-loop init /tmp/agent-loop-release-smoke
   ```

5. Review the README, changelog, license, security policy, and release notes.
6. Run the documented offline smoke tests. Real Codex/Claude calls are manual
   and must never be represented as passing CI unless they were actually run.

## Release contents

A release should include the source distribution, wheel, changelog entry, and
an installation example. Do not include secrets, user project data, session
snapshots, generated build directories, or private provider transcripts.

## Post-release

Create a GitHub release with the version and changelog, verify the package
metadata and links, and record any manual smoke limitations. Monitor issues for
installation failures and onboarding friction during the first release cycle.
