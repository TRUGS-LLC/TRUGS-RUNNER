# Contributing to the TRUGS runner

This document describes how to propose changes and run the repository's checks.

## Quick links

- **License:** [Apache 2.0](LICENSE) — contributions are licensed under the Apache License 2.0.
- **Scope:** [README Scope](README.md#scope).
- **Issue tracker:** [TRUGS-RUNNER issues](https://github.com/TRUGS-LLC/TRUGS-RUNNER/issues).

## Types of contribution

For a typo, documentation clarification or small fix, branch and open a pull request.
For anything beyond a small fix, open an issue first. Describe the proposed change
and how it can be checked. Behavior changes need tests.

## Workflow

1. Fork the repository and create a feature branch from `main`.
2. Make the change and add tests for changed behavior. Existing tests use TRUG/L
   comments to name what they verify.
3. Run `make check` in the [pinned checking environment](README.md#verify).
4. Commit the change with a clear description.
5. Open a pull request. Link the issue, describe the change and include the test results.

## Quality gates

The Makefile's `make check` runs formatting, lint, tests, shipped-graph validation
and compliance against the stored baseline. The check workflow runs it in pinned
offline containers on Python 3.11, 3.13 and 3.14. The run workflow checks the correct
and wrong workers on Python 3.11.

## Human merge

Only humans merge into `main`. Automated agents can open pull requests for review.

## Reporting vulnerabilities

Security issues do not go in the public issue tracker. Report them privately, as [SECURITY.md](SECURITY.md)
describes.

## Code of conduct

Be decent. Assume good faith. Criticize ideas, not people. We reserve the right to
remove contributions and contributors that make the project less welcoming.
