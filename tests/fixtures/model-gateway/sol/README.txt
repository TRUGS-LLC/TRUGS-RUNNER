These events and the executable are synthetic offline fixtures, written for
codex-jsonl-v1. They are not measured Codex events. PR8's host check measures
the actual event vocabulary against the decoder.

codex-exec-help.txt and codex-version.txt are copied verbatim from the
saved 0.163.0 command output. Tests use the saved help
as the section 5 argv fixture. No installed Codex command runs in the suite.
The test copies fake_codex.py to an absolute configured executable path and
adds its interpreter shebang. Its adjacent scenario file controls that test
fixture only; the production provider reads only its closed operator settings.
