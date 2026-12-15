# Contributing

1. Fork and create a feature branch.
2. `pip install -r requirements-dev.txt`
3. Make your change and add or update tests.
4. Run `ruff check . && ruff format . && bandit -q -r src && cfn-lint template.yaml && pytest`.
5. Open a pull request. CI must pass.

Security issues: please follow [SECURITY.md](SECURITY.md) instead of opening a public issue.
