#!/usr/bin/env bash
# Build the image with Cloud Build, push it to Artifact Registry and deploy both services.
#
#   scripts/deploy.sh                    # development: the app scales to zero when idle
#   MIN_INSTANCES=1 scripts/deploy.sh    # submission: one app instance always on, data survives idle
#
# Every deploy starts a fresh container, so the SQLite data is reset to the seeded demo data.
# Run scripts/gcp-setup.sh once before the first deploy.
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-asia-south1}"
MIN_INSTANCES="${MIN_INSTANCES:-0}"
APP_SA="kavach-app@${PROJECT}.iam.gserviceaccount.com"
RISK_SA="kavach-risk@${PROJECT}.iam.gserviceaccount.com"
[ -n "$PROJECT" ] || { echo "No project: run 'gcloud config set project <id>' or set PROJECT" >&2; exit 1; }

# The risk service's stable URL, known before it is deployed: its agent card advertises it, and
# the app calls it (with an identity token: the service is private).
NUMBER="$(gcloud projects describe "$PROJECT" --format 'value(projectNumber)')"
RISK_URL="https://kavach-risk-$NUMBER.$REGION.run.app"

TAG="$(git rev-parse --short HEAD)"
git diff --quiet HEAD -- src pyproject.toml uv.lock Dockerfile || TAG="$TAG-dirty-$(date +%s)"
IMAGE="$REGION-docker.pkg.dev/$PROJECT/kavach/kavach:$TAG"
VERTEX_ENV="GOOGLE_GENAI_USE_VERTEXAI=TRUE,GOOGLE_CLOUD_PROJECT=$PROJECT,GOOGLE_CLOUD_LOCATION=global"
VERTEX_ENV="$VERTEX_ENV,KAVACH_GCP_PROJECT=$PROJECT,KAVACH_GCP_LOCATION=global"
# Spans from both services go to Cloud Trace (ticket 11; gcp-setup.sh grants the role).
VERTEX_ENV="$VERTEX_ENV,KAVACH_TRACING=cloud"
# Secret Manager secrets mounted as environment variables (created by scripts/gcp-setup.sh).
SECRETS="KAVACH_SIGNING_KEY=kavach-signing-key:latest"
SECRETS="$SECRETS,KAVACH_DEMO_STAFF_PASSWORD=kavach-demo-staff-password:latest"
SECRETS="$SECRETS,KAVACH_VAPID_PRIVATE_KEY=kavach-vapid-private-key:latest"

# Optional Twilio settings (WhatsApp and/or SMS), read from .env (never printed). The auth token is
# a secret; the rest are plain settings. "^|^" makes "|" the separator, since values may hold
# spaces, commas or "@" (an email address).
env_value() { grep -E "^$1=" .env 2>/dev/null | cut -d= -f2- || true; }
TWILIO_ENV=""
if [ -n "$(env_value KAVACH_TWILIO_ACCOUNT_SID)" ]; then
  TWILIO_ENV="|KAVACH_TWILIO_ACCOUNT_SID=$(env_value KAVACH_TWILIO_ACCOUNT_SID)"
  # Empty values switch a channel off: WhatsApp needs a "from", SMS needs an SMS number.
  for name in WHATSAPP_FROM JOIN_PHRASE SMS_FROM; do
    value="$(env_value "KAVACH_TWILIO_$name")"
    if [ -n "$value" ]; then TWILIO_ENV="$TWILIO_ENV|KAVACH_TWILIO_$name=$value"; fi
  done
  # Optional Content Template SIDs (HX...); senders that refuse plain text need them.
  for name in CODE ALERT PACKET; do
    value="$(env_value "KAVACH_TWILIO_TEMPLATE_$name")"
    if [ -n "$value" ]; then TWILIO_ENV="$TWILIO_ENV|KAVACH_TWILIO_TEMPLATE_$name=$value"; fi
  done
  SECRETS="$SECRETS,KAVACH_TWILIO_AUTH_TOKEN=kavach-twilio-auth-token:latest"
fi

# Optional Meta WhatsApp Cloud API (used instead of Twilio when set). Token, app secret and verify
# token are secrets; the phone number ID and display number are plain settings.
META_ENV=""
if [ -n "$(env_value KAVACH_META_ACCESS_TOKEN)" ]; then
  META_ENV="|KAVACH_META_PHONE_NUMBER_ID=$(env_value KAVACH_META_PHONE_NUMBER_ID)"
  META_ENV="$META_ENV|KAVACH_META_WHATSAPP_NUMBER=$(env_value KAVACH_META_WHATSAPP_NUMBER)"
  version="$(env_value KAVACH_META_GRAPH_VERSION)"
  if [ -n "$version" ]; then META_ENV="$META_ENV|KAVACH_META_GRAPH_VERSION=$version"; fi
  SECRETS="$SECRETS,KAVACH_META_ACCESS_TOKEN=kavach-meta-access-token:latest"
  SECRETS="$SECRETS,KAVACH_META_APP_SECRET=kavach-meta-app-secret:latest"
  SECRETS="$SECRETS,KAVACH_META_VERIFY_TOKEN=kavach-meta-verify-token:latest"
fi

# Optional email over SMTP (Gmail with an app password). The app password is a secret.
EMAIL_ENV=""
if [ -n "$(env_value KAVACH_EMAIL_USER)" ]; then
  EMAIL_ENV="|KAVACH_EMAIL_USER=$(env_value KAVACH_EMAIL_USER)"
  SECRETS="$SECRETS,KAVACH_EMAIL_APP_PASSWORD=kavach-email-app-password:latest"
fi

# Ask Kavach (ticket 12): the staff console's chat talks to the back-office agent, if it has been
# deployed (scripts/deploy-agent.sh). Found by display name; without it the chat is off.
AGENT_REGION="${AGENT_REGION:-us-central1}"
AGENT_ENV=""
BACK_OFFICE_AGENT="$(curl -fsS -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "https://$AGENT_REGION-aiplatform.googleapis.com/v1/projects/$PROJECT/locations/$AGENT_REGION/reasoningEngines" 2>/dev/null |
  python3 -c '
import json, sys
names = [e["name"] for e in json.load(sys.stdin).get("reasoningEngines", [])
         if e.get("displayName") == "Kavach back office"]
print(names[0] if names else "")' 2>/dev/null || true)"
if [ -n "$BACK_OFFICE_AGENT" ]; then AGENT_ENV="|KAVACH_BACK_OFFICE_AGENT=$BACK_OFFICE_AGENT"; fi

# Morning digest: once scripts/schedule-digest.sh has made the scheduler's service account, the
# app accepts that account's identity token on /api/jobs/morning-digest. Without it the route is off.
SCHEDULER_SA="kavach-scheduler@${PROJECT}.iam.gserviceaccount.com"
if gcloud iam service-accounts describe "$SCHEDULER_SA" --project "$PROJECT" >/dev/null 2>&1; then
  AGENT_ENV="$AGENT_ENV|KAVACH_SCHEDULER_SERVICE_ACCOUNT=$SCHEDULER_SA"
fi

echo "1/4 Building $IMAGE with Cloud Build"
gcloud builds submit --project "$PROJECT" --region "$REGION" \
  --config cloudbuild.yaml --substitutions "_IMAGE=$IMAGE" .

echo "2/4 Deploying kavach-risk (private: only kavach-app may call it)"
gcloud run deploy kavach-risk --project "$PROJECT" --region "$REGION" --image "$IMAGE" \
  --command kavach-risk --port 8081 --service-account "$RISK_SA" --no-allow-unauthenticated \
  --min-instances 0 --max-instances 3 --cpu 1 --memory 1Gi --cpu-boost \
  --set-env-vars "$VERTEX_ENV,KAVACH_RISK_AGENT_URL=$RISK_URL" --quiet
gcloud run services add-iam-policy-binding kavach-risk --project "$PROJECT" --region "$REGION" \
  --member "serviceAccount:$APP_SA" --role roles/run.invoker --quiet >/dev/null

echo "3/4 Deploying kavach-app (public HTTPS, exactly one instance for SQLite, min $MIN_INSTANCES)"
gcloud run deploy kavach-app --project "$PROJECT" --region "$REGION" --image "$IMAGE" \
  --port 8080 --service-account "$APP_SA" --allow-unauthenticated \
  --min-instances "$MIN_INSTANCES" --max-instances 1 --cpu 1 --memory 1Gi --cpu-boost \
  --timeout 3600 \
  --set-env-vars "^|^${VERTEX_ENV//,/|}|KAVACH_COOKIE_SECURE=true|KAVACH_DEMO_MODE=true|KAVACH_ARMOR_TEMPLATE=kavach-screen|KAVACH_ARMOR_LOCATION=$REGION|KAVACH_RISK_AGENT_URL=$RISK_URL$TWILIO_ENV$META_ENV$EMAIL_ENV$AGENT_ENV" \
  --set-secrets "$SECRETS" \
  --quiet

APP_URL="$(gcloud run services describe kavach-app --project "$PROJECT" --region "$REGION" \
  --format 'value(status.url)')"
echo "4/4 Checking $APP_URL/health"
curl -fsS "$APP_URL/health" && echo
echo "App:   $APP_URL"
echo "Staff: $APP_URL/staff/"
