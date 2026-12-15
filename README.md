# Serverless URL Shortener on AWS

![CI/CD](https://github.com/MahjabeenKurshith/serverless-url-shortener/actions/workflows/ci-cd.yml/badge.svg)

A URL shortener built entirely on AWS serverless services and defined as code with AWS SAM. Creating links is protected by an API key; following links is public. It counts clicks, expires old links automatically, and costs almost nothing when idle.

## Architecture

```mermaid
flowchart LR
    user([Client / Browser])
    api[API Gateway<br/>HTTP API]
    auth[Lambda<br/>authorizer]
    ssm[(SSM Parameter Store<br/>SecureString API key)]
    create[Lambda<br/>create]
    redirect[Lambda<br/>redirect]
    ddb[(DynamoDB<br/>links table)]
    cw[CloudWatch<br/>Logs + Alarms]
    sns[SNS topic<br/>email alerts]

    user -- "POST /shorten + x-api-key" --> api
    user -- "GET /{code} (public)" --> api
    api -- "write requests only" --> auth
    auth --> ssm
    api --> create
    api --> redirect
    create -- "PutItem (conditional)" --> ddb
    redirect -- "UpdateItem (atomic click count)" --> ddb
    create -.-> cw
    redirect -.-> cw
    auth -.-> cw
    cw -.-> sns
```

| Service | Role |
| --- | --- |
| API Gateway (HTTP API) | Public HTTPS endpoint, CORS, per-route throttling, access logs |
| Lambda authorizer | Checks the `x-api-key` header on write requests; fails closed |
| SSM Parameter Store | Holds the API key as a SecureString (free tier, encrypted with KMS) |
| Lambda (Python 3.12, arm64) | `create` writes links, `redirect` resolves them |
| DynamoDB (on-demand) | Link storage; TTL attribute expires links automatically |
| CloudWatch + SNS | Log retention, error and 4xx-burst alarms, optional email alerts |
| IAM | One least-privilege role per function |
| GitHub Actions | Lint, security scan, test, and deploy via OIDC (no stored AWS keys) |

Design decisions and trade-offs: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Threat model and key handling: [SECURITY.md](SECURITY.md).

## Features

- API-key authentication on link creation (constant-time check, fails closed, rotation without redeploy)
- Random 7-character base62 codes generated with `secrets`; collision-safe conditional writes
- Per-link expiry (1-365 days) via DynamoDB TTL, double-checked at read time
- Atomic click counter updated in the same request as the lookup
- Destination validation: public http(s) hosts only; no credentials in URLs, private or loopback IPs, numeric-host tricks, control characters, or links back to the shortener
- Strict single-origin CORS, route-level throttling, security response headers
- Fully unit-tested against mocked AWS services (no AWS account needed to run the tests)

## API

### `POST /shorten` (requires `x-api-key`)

```bash
curl -X POST "$API_URL/shorten" \
  -H "Content-Type: application/json" \
  -H "x-api-key: $API_KEY" \
  -d '{"url": "https://example.com/some/very/long/path", "ttl_days": 7}'
```

`ttl_days` is optional (default 30, range 1-365).

```json
{
  "code": "k3Xp9aQ",
  "short_url": "https://abc123.execute-api.us-east-1.amazonaws.com/k3Xp9aQ",
  "long_url": "https://example.com/some/very/long/path",
  "expires_at": 1767225600
}
```

| Status | Meaning |
| --- | --- |
| 201 | Link created |
| 400 | Invalid JSON, URL, or `ttl_days` (body contains an `error` message) |
| 401 / 403 | Missing or invalid API key |
| 429 | Throttled |
| 500 | Internal error or no free code after 5 attempts |

### `GET /{code}` (public)

| Status | Meaning |
| --- | --- |
| 302 | Redirect to the original URL (`Location` header) |
| 400 | Malformed code |
| 404 | Unknown code |
| 410 | Link has expired |

## Project structure

```
.
├── src/
│   ├── authorizer/app.py    # x-api-key check against SSM
│   ├── create/app.py        # POST /shorten handler
│   └── redirect/app.py      # GET /{code} handler
├── tests/                   # pytest + moto
├── frontend/index.html      # optional demo UI
├── docs/
│   ├── ARCHITECTURE.md      # design decisions and trade-offs
│   └── DEPLOYMENT.md        # AWS + GitHub Actions OIDC setup
├── SECURITY.md              # threat model, key rotation, hardening checklist
├── .github/                 # CI/CD workflow and Dependabot config
├── template.yaml            # all infrastructure (AWS SAM)
└── samconfig.toml
```

## Getting started

### Prerequisites

- An AWS account and credentials configured locally (`aws configure`)
- [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html)
- Python 3.12

### Run the tests

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
ruff check . && bandit -q -r src && cfn-lint template.yaml
```

### Deploy

**1. Create the API key (once, before the first deploy).** The template reads it from SSM; CloudFormation cannot create SecureStrings, so you create it yourself and it never appears in the repo or template.

```bash
API_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
aws ssm put-parameter --name /url-shortener/api-key --type SecureString --value "$API_KEY"
echo "$API_KEY"    # save it in a password manager
```

**2. Build and deploy.** `AllowedOrigin` is required and must be a single origin (no wildcards). For local testing use `http://localhost:8000`.

```bash
sam build
sam deploy --guided --parameter-overrides AllowedOrigin=http://localhost:8000 AlertEmail=you@example.com
```

**3. Try it.**

```bash
API_URL=$(aws cloudformation describe-stacks --stack-name url-shortener \
  --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" --output text)

curl -i -X POST "$API_URL/shorten" -H "Content-Type: application/json" \
  -d '{"url": "https://aws.amazon.com/lambda/"}'          # expect 401 (no key)

curl -X POST "$API_URL/shorten" -H "Content-Type: application/json" -H "x-api-key: $API_KEY" \
  -d '{"url": "https://aws.amazon.com/lambda/"}'          # expect 201

curl -i "$API_URL/<code-from-response>"                    # expect 302 + Location
```

### Demo UI (optional)

Set `API_URL` in `frontend/index.html`, then serve the folder so the browser sends a real origin (opening the file directly won't work with CORS):

```bash
cd frontend && python3 -m http.server 8000     # then open http://localhost:8000
```

Type your API key into the page; it is kept in memory only. To host it for real, put it on S3 + CloudFront and redeploy with `AllowedOrigin` set to that site's origin.

## CI/CD

Every push and pull request runs lint, bandit, cfn-lint, and unit tests. Deploying is manual: open the Actions tab, choose Run workflow on main, and it runs sam deploy, authenticating through GitHub OIDC. Setup steps are in docs/DEPLOYMENT.md.

## Security summary

- Writes need an API key; reads are public by design
- Key stored only in SSM (SecureString); compared in constant time; rotation needs no redeploy
- Each function's IAM role allows exactly the actions it needs on exactly one resource
- CORS locked to one origin; per-route throttling; access logs record routes, not short codes
- No AWS secrets in GitHub; deploys use short-lived OIDC credentials, with `id-token` permission on the deploy job only

Known limits (single shared key, no per-IP rate limiting, no malicious-domain feed) and the full checklist are in [SECURITY.md](SECURITY.md).

## Cost

Everything is pay-per-use, so an idle deployment costs close to nothing. At hobby-level traffic expect well under a dollar monthly. Check current [AWS pricing](https://aws.amazon.com/pricing/) for API Gateway, Lambda, DynamoDB, and CloudWatch Logs before putting it under real load, and set an AWS Budget alert.

## Teardown

```bash
sam delete --stack-name url-shortener
aws ssm delete-parameter --name /url-shortener/api-key
```

## Roadmap

- [ ] Cognito (JWT authorizer) for per-user accounts and revocation
- [ ] CloudFront in front of the API, with AWS WAF rate-based rules (HTTP APIs cannot attach WAF directly)
- [ ] Custom domain with Route 53 and ACM
- [ ] Destination reputation check (for example Google Safe Browsing)
- [ ] `GET /stats/{code}` endpoint and per-day click analytics
- [ ] Serve the frontend from S3 + CloudFront inside the same template

## License

MIT, see [LICENSE](LICENSE).
