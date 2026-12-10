# Security policy

## Scope

ClaimIQ is a local reference implementation using synthetic insurance records. It is not production-ready and must not process real claim, policyholder or payment data. Demo identities and role checks are not authentication. A caller with local access can invoke the demo services; do not expose Streamlit, Temporal or the local MCP process to untrusted users.

## Safe operation

- Use offline mode by default. Live mode sends scoped synthetic evidence to the configured OpenAI service and can incur charges.
- Keep API credentials in the local environment; never commit `.env`, generated data, logs or evaluation results.
- Use an isolated development environment, restrict network access and clean up remote retrieval resources after testing.
- Production adaptation requires authenticated principals, server-side authorization, tenant isolation, encrypted storage and transport, audit retention, rate limits and independent security testing.

## Reporting

Report suspected vulnerabilities privately through the repository's security reporting mechanism if enabled, or contact the maintainer privately. Do not include real credentials or personal information in public issues. Rotate any exposed credential immediately.

## Release gate

Before public release: inspect all Git refs and history, scan dependencies and secrets, review binary artifacts and metadata, verify licensing, and review CI results. A clean pattern scan alone is not a security certification.
