# Contributing

Bug reports with the command, its output and your system help most. For changes:

1. `python -m pip install reportlab pillow pypdf`, Node 22 or newer.
2. Make the change, and add a test that fails without it.
3. `python -m unittest discover -s tests -v`
4. Open a pull request. The emulator workflow also runs on GitHub after merging.

Good to know:

- **Honesty rules come first.** Changes that let a result pass without proof will not be accepted.
- **New test cases** go into `skills/mobile-app-audit/assets/catalog.psv`, with a line in `howto.psv` if people tend to skip them. Word them for any app.
- **Scripts** use the Python standard library only, apart from the report builder, and must work on Windows.
- **Text** is plain English, short, and written for a developer in a hurry.
- Never commit real credentials, not even expired ones. Tests assemble fake keys at run time.
