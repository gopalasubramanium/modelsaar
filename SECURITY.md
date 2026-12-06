# Security policy

ModelSaar is a local gateway that handles API keys and forwards prompts to inference backends.

**Reporting.** Please report vulnerabilities privately to the maintainer, Gopala Subramanium
(gopalasubramanium@gmail.com), or via GitHub's private vulnerability reporting on this repository,
rather than in public issues. Include version, configuration shape (no keys), and
reproduction steps. Expect an acknowledgement within 7 days.

**Scope.** Authentication bypass, admin/inference privilege confusion, backend destination
confusion (SSRF), prompt/secret leakage into logs or decision records, failover that violates hard
constraints, and anything that lets request content control routing policy.

**Defaults** are documented in `docs/privacy.md`. Dependency auditing (`pip-audit`) and secret
scanning run in CI; workflow permissions are read-only and CI contains no credentials or private
prompts.

**Trust loopback** (`security.trust_loopback`, `serve --trust-loopback`) is off by default and refused
unless the gateway binds exactly `127.0.0.1`, `allow_lan` is false and no container marker is present
(`docs/installation.md`). The admin key is always required.
