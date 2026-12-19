# Working on Remoter

## Agent assignments

For Windows release builds and changes that span multiple workflows, delegate
independent work to the relevant project agents under .codex/agents.

- remoter_workflows implements assigned changes to the queue, Gmail bridge,
  screenshot capture, and result delivery.
- remoter_windows_build owns launcher integration, packaging, and the Windows
  executable. Build after the implementation is integrated.
- remoter_verification independently reviews changes and runs focused checks.
  Start with automated tests and coordinate Windows GUI smoke checks with the lead.

The lead defines file ownership before parallel edits, integrates the changes,
and reports what passed and what remains unverified. Use one owner for the
release executable and avoid concurrent workers on the same queue. For a
small change, use only the roles that have independent work.

## Repository map

- src/ contains the Node worker, preview and goal logic, and Python Gmail bridge.
- src/windows/ contains the Windows Forms launcher and Explorer capture.
- tests/ contains automated tests.
- scripts/ contains launcher implementation. Start-Remoter.ps1 and worker.mjs are
  existing entry points.
- packaging/ contains the Windows build script. The v1.1 output is
  remoterv1_1.exe in the repository root.
- .remoter-local/ contains live settings, credentials, queues, and legacy results.
- products/ contains new results, grouped by goal, mail, or manual queue.

## Build and test

From the repository root with Node.js on PATH and the Python dependencies installed:

    powershell.exe -NoProfile -File packaging/Build-Remoter.ps1
    .venv/Scripts/python.exe -m unittest discover -s tests -v

Use a temporary queue and mock Gmail transport for automated tests. Use the
normal launcher and an unlocked desktop for interactive Windows smoke tests.
Preserve sender checks, approvals, and attachment restrictions. Keep secrets,
live queue contents, and user files out of diffs and test output. Get user
authorization before sending live mail or making destructive changes.
