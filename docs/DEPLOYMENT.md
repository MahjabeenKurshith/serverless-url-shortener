# Deployment guide

## 0. Create the API key (once per environment)

```bash
API_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
aws ssm put-parameter --name /url-shortener/api-key --type SecureString --value "$API_KEY"
```

Store the key in a password manager. The deploy fails to protect writes properly if this parameter is missing: the authorizer will deny every write request until it exists. Rotation steps are in [SECURITY.md](../SECURITY.md).

## 1. Manual deploy from your machine

```bash
aws configure                 # or use SSO / environment credentials
sam build
sam deploy --guided --parameter-overrides AllowedOrigin=https://links.example.com AlertEmail=you@example.com
```

`AllowedOrigin` has no default and must be a single origin (no wildcard, no trailing slash). Defaults for everything else are in `samconfig.toml` (region `us-east-1`); if you change the region there, change it in `.github/workflows/ci-cd.yml` too.

The deploying identity needs permission to enable API Gateway access logging (`logs:CreateLogDelivery`, `logs:UpdateLogDelivery`, `logs:PutResourcePolicy`, `logs:DescribeResourcePolicies`, `logs:DescribeLogGroups`). Administrator credentials already have these.

## 2. Automated deploys with GitHub Actions (OIDC)

The workflow assumes an IAM role through GitHub's OIDC provider, so no long-lived AWS keys are stored in the repository.

### a) Create the OIDC identity provider (once per AWS account)

IAM → Identity providers → Add provider

- Provider type: OpenID Connect
- Provider URL: `https://token.actions.githubusercontent.com`
- Audience: `sts.amazonaws.com`

### b) Create the deployment role

Trust policy (replace the account ID, MahjabeenKurshith, and repo name):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Federated": "arn:aws:iam::123456789012:oidc-provider/token.actions.githubusercontent.com"
      },
      "Action": "sts:AssumeRoleWithWebIdentity",
      "Condition": {
        "StringEquals": {
          "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
          "token.actions.githubusercontent.com:sub": "repo:MahjabeenKurshith/serverless-url-shortener:environment:production"
        }
      }
    }
  ]
}
```

The `sub` condition limits the role to the `production` environment of this one repository.

### c) Scope the role's permissions

A deploy role has to create IAM roles, so it is powerful. Reduce the blast radius in stages:

1. **First deploy:** use a temporary broad policy so you can see what the stack needs.
2. **Tighten:** in IAM Access Analyzer, generate a policy from the CloudTrail activity of the role, then replace the broad policy with it. Restrict resources to names that start with your stack name (`url-shortener-*`) where the service supports it.
3. **Constrain role creation:** add a permissions boundary to the roles CloudFormation creates, and limit `iam:PassRole` to those roles, so a compromised pipeline cannot mint an administrator.
4. **Protect the pipeline:** on the GitHub `production` environment, restrict deployments to the `main` branch and add required reviewers; enable branch protection on `main`.

The role does not need to read the API key; it never touches `/url-shortener/api-key`.

### d) Configure GitHub

1. Repo → Settings → Environments → New environment named `production`.
2. Repo → Settings → Secrets and variables → Actions:
   - Secret `AWS_ROLE_ARN`: the ARN of the role from step b
   - Variable `ALLOWED_ORIGIN`: your frontend origin (required; the deploy fails without it)
3. Push to main: the test job runs automatically. To deploy, open the Actions tab, pick the CI/CD workflow, and click Run workflow on main. Deploys never start on their own.

## 3. Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| `Not authorized to perform sts:AssumeRoleWithWebIdentity` | The `sub` in the trust policy doesn't match `repo:OWNER/REPO:environment:production`; check owner, repo name, and the environment name |
| Deploy fails with "Set the ALLOWED_ORIGIN repository variable" | The GitHub Actions variable is missing |
| Stack fails on `AllowedOrigin` | Value contains `*`, a path, or a trailing slash |
| Stack fails creating the stage with a CloudWatch Logs permission error | Deploying identity lacks the log delivery permissions listed in step 1 |
| Every write returns 403 even with the right key | Parameter missing or under 32 characters: check the authorizer's CloudWatch log and `AuthorizerErrorsAlarm` |
| Write returns 401 | No `x-api-key` header was sent |
| Browser shows a CORS error | `AllowedOrigin` doesn't match the page origin exactly (scheme, host, port), or the page was opened from `file://` |
| Link returns 404 right after creation | Using a different region or stack's URL than the one that created it |
