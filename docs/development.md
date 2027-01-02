# Development

Tests, evals and checks. Read [AGENTS.md](../AGENTS.md) first: it has the rules of the repository.

Read [AGENTS.md](../AGENTS.md) first: it has the rules of the repository, for people and agents. Then,
from the repository root:

```bash
bridge/.venv/bin/python -m pip install -e './bridge[dev]'
(cd bridge && .venv/bin/pytest -q -n 8 --dist loadgroup)     # ~2.5 min on 8 workers; ~13 min without -n
(cd bridge && .venv/bin/ruff check src/ tests/)
(cd rust && cargo test --release)                              # the Rust hooks (docs/rust.md)
```

- **Live tests.** A plain run never touches this Mac's real services. Tests marked
  `live` write to the real claude-mem worker or launch a real Chromium, so they run only
  when asked: `(cd bridge && EVE_LIVE=1 .venv/bin/pytest -q -m live)`.
- **Routing evals.** These call Jev, which receives the request text, and print their
  ship decision: `(cd bridge && .venv/bin/python tools/route_eval.py [--quit | --browser | --model jev --native])`.
  The app router's is `tools/app_route_eval.py [--fit | --holdout | --holdout2 | --report]`
  ([app router](app-router.md#commands)).
- **Firmware.** Host tests live in `firmware/claude_pet_stackchan/host/`; the
  [build guide](stackchan/build.md) covers hardware setup and bench conventions.
- **iPhone and widget logic, on the Mac.** `sh ios/EveLink/Tests/run.sh` and
  `sh widget/Tests/run.sh`.
- **The docs.** `(cd bridge && .venv/bin/pytest -q tests/test_docs_links.py)` fails on a link
  that does not resolve.

Hardware, live APIs and macOS-specific integrations need their own setup.
