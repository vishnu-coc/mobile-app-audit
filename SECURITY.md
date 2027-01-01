# Security

## Using the skill safely

- Test only apps and servers that you own or have permission to test. Use staging, not production.
- Load and brute-force testing (`load_test.py`) is **bounded and staging-only**. Every mode is capped (concurrency, request count, requests per second, duration and attempt count all have hard limits), redacts bodies, and refuses any host that is not in `test_hosts` — and refuses `production_hosts` outright. The flood and brute-force checks send a short, capped burst only to prove whether a defence (a rate limit, a lockout) fires, then stop. They never run the real attack and are not a denial-of-service tool. Even on staging, run them only on an app you own or have written permission to test.
- `privacy_sweep.py` only reads the responses already captured in `audit_output/`; it changes nothing and contacts no host.
- `audit_output/` can hold private data. It ignores itself in Git. Look through screenshots before you share a report: text is cleaned of credentials automatically, pictures are not.
- If you route Claude Code through a gateway such as OmniRoute, your code and logs go to the provider you chose there.

## Reporting a problem in this project

Please use "Report a vulnerability" on the repository's Security page, or open an issue without sensitive details. Examples: a secret that is not removed from evidence, or a request to a host that is not in `test_hosts`.
