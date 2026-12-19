# Member 1 update — applying the ZIP

This archive contains only the files changed or added to the uploaded project snapshot.
No Git commit or push was performed.

1. Back up your current repository (or check git status) before applying.
2. Extract the ZIP into the existing cddap-kairos repository root, not a nested folder.
3. Replace the listed files only if they match the uploaded snapshot or you have reviewed and merged any teammate edits.
4. Run: python -m unittest discover -s tests -v
5. Review git diff before committing yourself.

Existing files changed:
- README.md
- kairos/client.py
- kairos/protocol.py
- kairos/server.py
- tests/test_basic.py
- tests/test_protocol.py
- tests/test_server.py

New project files:
- tests/test_session.py
- docs/member1-rfc-section4.md

Original project files deliberately unchanged (SHA-256):
- analyze.py  dc620f6925a36cc79c9652b17256f91d65173ff396a4c17fac9fbc4c33869afc
- kairos/__init__.py  025beeac496ade14fadb76496fe22d26645f89ebbc6303c269df01802545353c
- kairos/packetlog.py  e30870e1b644ced75983d42ad893c24736a833a768f0d02fc4bd5ad260c930ee
- run_baseline.bat  eef8b4254cd9e0ad33b4a4c76ae1d095cea1174330846674a76160e19f921919
- run_baseline.py  a3fb0ce221c301c87541570038c50f7334c740ceaab1c3ed89b57284ff25f988
- run_baseline.sh  229cfaee593d00a8fcd2abaebc50c5a174f5acf857dbee7cee9746834d4d9030
- scripts/netem.sh  2b62a7c1897453eeb3b9c51075c380521dc85278ba39269d9b648cea8cb9ea1e
- tests/__init__.py  e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855

The application still uses the Python standard library. The original RWO filter and scheduler sleep/spin mechanism are preserved. The client changes are necessary for the updated session and readiness fields. The body layouts have changed; merge all endpoint updates together.
