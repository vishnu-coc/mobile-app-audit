# Security

## Using the skill safely

- Test only apps and servers that you own or have permission to test. Use staging, not production.
- `audit_output/` can hold private data. It ignores itself in Git. Look through screenshots before you share a report: text is cleaned of credentials automatically, pictures are not.
- If you route Claude Code through a gateway such as OmniRoute, your code and logs go to the provider you chose there.

## Reporting a problem in this project

Please use "Report a vulnerability" on the repository's Security page, or open an issue without sensitive details. Examples: a secret that is not removed from evidence, or a request to a host that is not in `test_hosts`.
