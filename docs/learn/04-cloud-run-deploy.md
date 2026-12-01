# 04 · Deploy to Cloud Run: an HTTPS URL for the phone

Ticket: #15 · Phase 1

## What we built

Kavach now runs on Google Cloud, in project `kavach-godofcode`, region `asia-south1` (Mumbai):

| Service | URL | Who can call it |
|---|---|---|
| `kavach-app` | https://kavach-app-286953050063.asia-south1.run.app | Anyone (public HTTPS); staff pages need sign-in |
| `kavach-risk` | https://kavach-risk-286953050063.asia-south1.run.app | Only the `kavach-app` service account |

Cloud Run also gives each service a second, older-style URL (`https://kavach-app-nmx5frn6ka-el.a.run.app`).
Both are stable and point to the same service.

Two scripts:

```bash
scripts/gcp-setup.sh                   # once: APIs, image repository, service accounts, secrets
scripts/deploy.sh                      # every deploy: build, push, deploy both services
MIN_INSTANCES=1 scripts/deploy.sh      # before submission: keep one app instance always on
```

## The design (your decision)

**Data on Cloud Run:** during development the app scales to zero when idle (`min-instances=0`) to
save credit. Before submission it is redeployed with `MIN_INSTANCES=1`, so one instance stays warm and
judges' cases survive between visits. A redeploy always resets the data to the seeded demo data.

| Event | `min-instances=0` (now) | `min-instances=1` (submission) |
|---|---|---|
| Redeploy | Data reset | Data reset |
| ~15 min with no traffic | Instance stopped, data reset; next visit waits for a cold start | Instance stays, data kept |
| Cloud Run restarts the container (rare) | Data reset | Data reset |

## Concepts

### Cloud Run

Cloud Run runs a container image as an HTTPS service. You don't manage servers: it starts container
instances when requests arrive and stops them when idle. Things to remember:

- **Instances are disposable.** Anything written to the container's disk lives in memory and disappears
  when the instance stops. That is why SQLite data resets (ADR 0001 accepted this for the demo).
- **`--max-instances 1` for the app.** Two instances would each have their own SQLite file, so a case
  created on one would be missing on the other. The risk service has no data, so it may scale to 3.
- **`--min-instances`** keeps instances warm. Idle instances are billed at a lower rate (roughly $10 a
  month for ours, estimated), well within the credit.
- **`--cpu-boost`** gives extra CPU while the container starts, which shortens the cold start (ADK is a
  large import).
- **One image, two services.** `kavach-risk` is the same image started with `--command kavach-risk` and
  `--port 8081`, exactly like the `risk` service in `docker-compose.yml`.

### Artifact Registry and Cloud Build

- **Artifact Registry** stores the images: `asia-south1-docker.pkg.dev/kavach-godofcode/kavach/kavach:<git sha>`.
  Tagging with the commit means every deployed revision maps to one commit.
- **Cloud Build** builds the image in Google's cloud (`cloudbuild.yaml`). That avoids a classic Mac
  problem: Apple Silicon builds `arm64` images, but Cloud Run runs `amd64`.
- **`.gcloudignore`** decides what is uploaded to Cloud Build. It includes `.gitignore` and
  `.dockerignore`, so `.env`, the database and learner notes never leave the laptop
  (`gcloud meta list-files-for-upload .` shows the exact list).

### Service accounts (least privilege)

A service account is an identity for software, the way a staff login is an identity for a person.
Each service runs as its own:

| Service account | Can | Cannot |
|---|---|---|
| `kavach-app` | Call Gemini on Vertex AI; read the two Kavach secrets; call `kavach-risk` | Anything else in the project |
| `kavach-risk` | Call Gemini on Vertex AI | Read secrets; call the app |

`kavach-risk` is deployed with `--no-allow-unauthenticated`: Google's front end rejects any request
without a Google identity token that has the `run.invoker` role on it (we saw `403` for a plain `curl`).
In ticket 05 the app will attach its identity token when it calls the Risk Specialist over A2A.

### Secret Manager

`KAVACH_SIGNING_KEY` and `KAVACH_DEMO_STAFF_PASSWORD` live in Secret Manager as `kavach-signing-key`
and `kavach-demo-staff-password`. `deploy.sh` mounts them as environment variables
(`--set-secrets ...:latest`). They are not in the image, the repo or the deploy command. Only the
`kavach-app` service account can read them. `gcp-setup.sh` copies them from your `.env` by piping the
value into gcloud, so they are never printed. Re-run it after changing `.env`, then redeploy.

Because the signing key is the same on every instance and restart, staff stay signed in across
restarts (the staff rows are reseeded with the same ids).

### HTTPS-only cookies

`deploy.sh` sets `KAVACH_COOKIE_SECURE=true`, so the staff session cookie carries the `Secure` flag
and is never sent over plain HTTP. The login response on Cloud Run shows
`HttpOnly; Max-Age=28800; Path=/; SameSite=strict; Secure`.

## Troubleshooting we hit

- **`429 RATE_LIMIT_EXCEEDED` on `gcloud projects describe`.** gcloud was using Google's shared
  client quota (consumer project `32555940559`). Fix: count gcloud's calls against our own project:
  `gcloud config set billing/quota_project kavach-godofcode` (and the Resource Manager API is enabled
  by `gcp-setup.sh`).
- **A first page load that hung for about 20 seconds.** The logs showed the server answered in 3.5 ms and the
  browser retried the same request 20 seconds later: a dropped network response, not the app. It did not
  recur. It did reveal that the customer app shows an empty shell while loading; the design pass
  (ticket 12) adds a loading state.

## How to verify

```bash
scripts/deploy.sh                                                     # prints the URLs at the end
curl -s https://kavach-app-286953050063.asia-south1.run.app/health    # {"status":"ok",...}
curl -s -o /dev/null -w '%{http_code}\n' \
  https://kavach-risk-286953050063.asia-south1.run.app/health         # 403: private
curl -s -o /dev/null -w '%{http_code}\n' \
  https://kavach-app-286953050063.asia-south1.run.app/api/staff/cases # 401: staff only
```

Then on your phone, open `/customer/?customer=C001`, close the FD, and see the pause screen. On a
laptop, sign in to `/staff/` and hold and release the case.

## Concepts to remember

- **Disposable instances**: never keep state you care about on a Cloud Run container's disk.
- **Least privilege**: one service account per service, only the roles it needs.
- **Secrets are configuration, not code**: stored in Secret Manager, mounted at deploy time.
- **One switch for submission**: `MIN_INSTANCES=1 scripts/deploy.sh`.
