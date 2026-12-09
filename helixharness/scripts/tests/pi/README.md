# Pi adapter tests

All fixtures are synthetic. Native tests use an isolated Pi profile, local package
installation and a loopback scripted model. They never require paid-model
credentials, read another host's conversations or change its installation.

Install the official `@earendil-works/pi-coding-agent@1.7.0` and TypeScript in a
temporary dependency directory. For source tests, link the repository-root `node_modules` to
that dependency directory. Use a directory junction on Windows. From the plugin root:

```sh
bun test scripts/tests/pi
python3.12 -m unittest discover -s scripts/tests -p 'test_pi_*.py'
```

Native integration is opt-in:

```sh
export HELIXHARNESS_PI_E2E=1
export HELIXHARNESS_PI_CLI=/absolute/test-runtime/node_modules/.bin/pi
python3.12 -m unittest discover -s scripts/tests -p test_pi_native.py -v
bun test scripts/tests/pi
```

On native Windows use Git for Windows Bash, Python 3.10+ and Node. Point the
test CLI at the installed JavaScript entry. The Windows job uses Python 3.12 and
a ConPTY terminal for the same prefix, Tab and reload assertions as POSIX.

```powershell
python -m pip install --only-binary=:all: pywinpty==2.0.15
$env:HELIXHARNESS_PI_E2E = '1'
$env:HELIXHARNESS_PI_CLI = 'C:\test-runtime\node_modules\@earendil-works\pi-coding-agent\dist\bundle\cli.js'
python -m unittest discover -s scripts/tests -p test_pi_native.py -v
bun test --timeout 30000 scripts/tests/pi
```

On POSIX use `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, and
`GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/dev/null`
when running synthetic Git fixtures. Temporary dependency links are development
resources, excluded from the Pi distribution and must not be committed.

Coverage includes colon completion and execution, nine command projections,
runtime/source/session binding, model switches, RPC lifecycle, independent
reviewers, nested jobs, cancellation, AFK questions, path boundaries, UT atomic
publication, stage telemetry and deduplication. The Python shared suite retains
Init gates and original-host regression coverage.

These automated checks cover transport and contract behavior. Evaluate real-model
workflows from their artifacts and review results. See the [Pi installer](../../../hosts/pi/installer.md)
for the stable release scope, telemetry limitations and Windows acceptance status.
