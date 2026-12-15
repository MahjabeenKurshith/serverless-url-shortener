# Architecture and design decisions

## Request flow

**Create:** client sends `POST /shorten` with an `x-api-key` header → HTTP API invokes the **authorizer** Lambda, which compares the header with the SSM SecureString (cached for 5 minutes) → only if authorized, the `create` Lambda validates the URL and `ttl_days`, generates a random code, and writes the item with `attribute_not_exists(code)`. On a collision it retries up to 5 times.

**Redirect:** client opens `GET /{code}` (no authorizer) → `redirect` Lambda runs one `UpdateItem` that increments `clicks`, requires the item to exist, and returns the new item. If the item is past `expires_at` it answers 410; otherwise 302.

## Data model

Single table, partition key `code` (string).

| Attribute | Type | Notes |
| --- | --- | --- |
| `code` | S | Partition key |
| `long_url` | S | Destination |
| `created_at` | N | Unix seconds |
| `expires_at` | N | DynamoDB TTL attribute |
| `clicks` | N | Atomic counter |

Access is always by exact key, so no secondary indexes are needed.

## Decisions

| Decision | Why | Trade-off |
| --- | --- | --- |
| **HTTP API** instead of REST API | Cheaper, lower latency, simpler config | No usage plans or native API keys, and WAF cannot attach directly (needs CloudFront in front) |
| **Lambda authorizer + SSM key** instead of Cognito | Smallest thing that closes the open-write hole for a single-owner tool; free parameter storage; key rotation without redeploy; easy to unit test | One shared key, so no per-user revocation. Cognito/JWT is the upgrade path |
| **SSM Parameter Store** instead of Secrets Manager | SecureString standard parameters have no per-secret charge | No built-in automatic rotation; rotate manually |
| **Authorizer fails closed** | A misconfiguration or outage must never open the write path | Writes stop if the parameter is deleted; an alarm tells you |
| **Key cached 5 min in Lambda + 5 min at API Gateway** | Avoids an SSM call and a Lambda invocation per request | An old key keeps working up to about 10 minutes after rotation |
| **Redirect stays public** | It is the whole point of a shortener; links are unguessable capability URLs | Anyone with a link can follow it, and codes can be scanned (404s are throttled and alarmed on) |
| **Strict URL validation** | Limits phishing-relay and internal-link abuse and blocks header injection via the `Location` value | A public malicious site still passes; needs a reputation feed for full coverage |
| **Single-origin CORS, no default** | Forces an explicit choice; the template rejects wildcards | Local dev needs `AllowedOrigin=http://localhost:8000` |
| **Tight throttle on `/shorten`** (2 req/s, burst 5) | Caps the damage of a leaked key and the cost of key guessing | Route-wide, not per client; legitimate bulk imports need a higher limit |
| **Access logs use route keys, not paths** | Short codes and destination URLs stay out of logs | Less detail when debugging a specific link |
| **Random codes** instead of hashing or a counter | Unguessable, no coordination between writers | Needs collision handling (conditional write + retry) |
| **302, not 301** | 301s are cached by browsers, so later clicks would bypass the counter and expiry | Slightly more load |
| **Combined lookup + click count** | One `UpdateItem` with `attribute_exists` replaces a get and an update | Expired links still get their counter incremented once per attempt |
| **TTL plus read-time expiry check** | TTL deletion can lag by up to about 48 hours; the check makes expiry exact | A few extra lines of code |
| **Three small functions** | Each gets a minimal IAM policy, its own logs, metrics, and alarms | Slightly more template |
| **arm64, 128 MB** | Cheaper per millisecond; workload is tiny and I/O bound | Raise memory if you add heavy dependencies |
| **On-demand DynamoDB** | Spiky, unpredictable traffic; no capacity planning | Provisioned is cheaper at steady, high volume |

## Failure modes

| Scenario | Behavior |
| --- | --- |
| API key parameter missing, unreadable, or under 32 characters | Authorizer denies every write and logs why; `AuthorizerErrorsAlarm` fires on exceptions |
| Wrong or missing key | 401 (header absent) or 403 (header wrong); counted in the 4xx alarm |
| Two creates generate the same code | One write fails its condition and retries with a new code |
| DynamoDB throttles or errors | Function logs the exception and returns 500; Lambda error alarms fire |
| Link is expired but not yet deleted | 410 from the read-time check |
| Traffic spike or abuse | Route throttles return 429 |
| Bad deploy | CloudFormation rolls back the stack |

## Observability

- Per-function logs with 14-day retention; API access logs with 30-day retention (JSON, source IP, route, status)
- Alarms (SNS to optional email): errors on all three functions, and 100 or more 4xx responses in 5 minutes
- Logs contain codes and click counts, never destination URLs or the API key
