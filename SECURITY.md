# Security Policy

## Reporting a vulnerability

If you discover a security issue in this project, please report it privately. **Do not** open a
public issue, post details publicly, or include exploit specifics in a pull request.

Email [servicecenter@burtonmi.gov](mailto:servicecenter@burtonmi.gov) with:

- a description of the issue and its potential impact, and
- steps to reproduce it (kept private).

We will acknowledge the report and follow up with next steps. Please allow reasonable time for a
fix before any public disclosure.

## Scope

This policy covers the code in this repository. It does not cover the City of Burton's production
infrastructure or networks; report operational or infrastructure concerns through the City IT
service desk rather than here.

## Handling secrets

This repository must not contain plaintext credentials, API keys, connection strings, or tokens.
If you find one committed, report it as above so the secret can be rotated and the history
scrubbed.
