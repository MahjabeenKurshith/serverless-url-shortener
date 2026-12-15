# Security

## Reporting a vulnerability

Please use GitHub's **Report a vulnerability** button (Security tab → Advisories) instead of opening a public issue.

## Threat model

The service has one sensitive action (creating links) and one public action (following them).

| Threat | Control | Residual risk |
| --- | --- | --- |
| Strangers creating links (spam, phishing, cost) | `POST /shorten` requires an `x-api-key` header, checked by a Lambda authorizer with a constant-time comparison; keys under 32 characters are refused; the authorizer fails closed on any error | One shared key: no per-user revocation or audit trail. Move to Cognito/JWT if you need users |
| Key guessing or brute force | Throttle of 2 req/s (burst 5) on `/shorten`; 256-bit random key; alarm on bursts of 4xx responses; access logs with source IP | Throttling is per route, not per client IP. Add CloudFront + WAF rate rules for per-IP limits |
| Key leaking from the repo | The key lives only in SSM Parameter Store (SecureString) and the user's password manager; the frontend asks for it at run time and never stores it | Anyone with the key can create links until you rotate it |
| Abuse as a phishing relay | Only public http(s) hosts; credentials in URLs, private/loopback/link-local IPs, numeric-host tricks, whitespace/control characters, and links back to the shortener are rejected | A public malicious site is still accepted. Add a domain denylist or a reputation API (for example Google Safe Browsing) before opening this to others |
| Header injection through the destination URL | Whitespace and control characters rejected before storage | None known |
| Enumerating short codes | 62^7 random codes; strict code format; 404 for unknown codes | Links are capability URLs: anyone holding a link can follow it |
| Excessive cross-origin use of the write API | CORS allows exactly one configured origin; wildcards are rejected by the template | CORS protects browsers only, not scripts. The API key is the real control |
| Data exposure | Encryption at rest, point-in-time recovery, logs hold codes and click counts but never destination URLs, and access logs record route keys instead of paths | Destination URLs are stored in plain text in DynamoDB (encrypted at rest) |
| Over-privileged functions | One IAM role per function: `PutItem`, `UpdateItem`, and `ssm:GetParameter` on a single parameter | None known |
| Stolen CI credentials | GitHub OIDC with a trust policy locked to this repo's `production` environment; no AWS keys in GitHub; `id-token` permission only on the deploy job | The deploy role is powerful by nature. See docs/DEPLOYMENT.md for tightening it |
| Vulnerable dependencies and workflows | Lambda code has no third-party runtime dependencies (boto3 comes from the runtime); Dependabot for Actions and pip; `bandit` in CI | Third-party Actions are pinned by version tag, not commit SHA |

## Operating the key

Create (once, before the first deploy):

```bash
API_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
aws ssm put-parameter --name /url-shortener/api-key --type SecureString --value "$API_KEY"
echo "$API_KEY"   # save it in a password manager, then clear your terminal
```

Rotate (for example every 90 days, or immediately if it leaks):

```bash
NEW_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
aws ssm put-parameter --name /url-shortener/api-key --type SecureString --overwrite --value "$NEW_KEY"
```

The old key can keep working for up to about 10 minutes, because both API Gateway (5 minutes) and the authorizer Lambda (5 minutes) cache the result.

## Hardening checklist before sharing publicly

- [ ] Set `AllowedOrigin` to your real frontend origin
- [ ] Set `AlertEmail` and confirm the SNS subscription
- [ ] Create an AWS Budget with an email alert
- [ ] Turn on GitHub branch protection for `main` and required reviewers on the `production` environment
- [ ] Enable GitHub secret scanning and push protection
- [ ] Replace the broad deploy-role permissions with a scoped policy (docs/DEPLOYMENT.md)
- [ ] Rotate the API key on a schedule
