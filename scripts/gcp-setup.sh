#!/usr/bin/env bash
# One-time Google Cloud setup for Kavach. Safe to re-run: every step checks before it creates.
#
#   scripts/gcp-setup.sh
#
# Needs: gcloud signed in as a project owner, and KAVACH_SIGNING_KEY + KAVACH_DEMO_STAFF_PASSWORD
# set in .env. Secret values are piped straight into Secret Manager and never printed.
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-asia-south1}"
REPO=kavach
APP_SA="kavach-app@${PROJECT}.iam.gserviceaccount.com"
RISK_SA="kavach-risk@${PROJECT}.iam.gserviceaccount.com"
[ -n "$PROJECT" ] || { echo "No project: run 'gcloud config set project <id>' or set PROJECT" >&2; exit 1; }
echo "Project $PROJECT, region $REGION"

echo "1/5 Enabling APIs"
gcloud services enable iam.googleapis.com cloudresourcemanager.googleapis.com \
  run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
  secretmanager.googleapis.com aiplatform.googleapis.com modelarmor.googleapis.com \
  telemetry.googleapis.com --project "$PROJECT"

echo "2/5 Artifact Registry repository '$REPO'"
gcloud artifacts repositories describe "$REPO" --location "$REGION" --project "$PROJECT" \
  >/dev/null 2>&1 ||
  gcloud artifacts repositories create "$REPO" --repository-format docker --location "$REGION" \
    --description "Kavach container images" --project "$PROJECT"

echo "3/5 Service accounts (one per service, least privilege)"
for name in kavach-app kavach-risk; do
  gcloud iam service-accounts describe "$name@$PROJECT.iam.gserviceaccount.com" \
    --project "$PROJECT" >/dev/null 2>&1 ||
    gcloud iam service-accounts create "$name" --display-name "Kavach $name" --project "$PROJECT"
done
for sa in "$APP_SA" "$RISK_SA"; do  # both call Gemini on Vertex AI and send traces (ticket 11)
  for role in roles/aiplatform.user roles/telemetry.tracesWriter; do
    gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$sa" \
      --role "$role" --condition None --quiet >/dev/null
  done
done

echo "4/5 Cloud Build may push images and write logs"
NUMBER="$(gcloud projects describe "$PROJECT" --format 'value(projectNumber)')"
BUILD_SA="$NUMBER-compute@developer.gserviceaccount.com"
for role in roles/artifactregistry.writer roles/logging.logWriter roles/storage.objectViewer; do
  gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$BUILD_SA" \
    --role "$role" --condition None --quiet >/dev/null
done

echo "5/5 Secrets from .env (values are not printed)"
secret_from_env() {
  local name="$1" var="$2" value current
  value="$(grep -E "^${var}=" .env 2>/dev/null | cut -d= -f2- || true)"
  [ -n "$value" ] || { echo "Set $var in .env first" >&2; exit 1; }
  if gcloud secrets describe "$name" --project "$PROJECT" >/dev/null 2>&1; then
    current="$(gcloud secrets versions access latest --secret "$name" --project "$PROJECT" 2>/dev/null || true)"
    if [ "$current" != "$value" ]; then
      printf '%s' "$value" | gcloud secrets versions add "$name" --data-file - --project "$PROJECT" >/dev/null
      echo "  $name: new version added"
    else
      echo "  $name: unchanged"
    fi
  else
    printf '%s' "$value" | gcloud secrets create "$name" --data-file - \
      --replication-policy automatic --project "$PROJECT" >/dev/null
    echo "  $name: created"
  fi
  # Only the app's service account may read it.
  gcloud secrets add-iam-policy-binding "$name" --member "serviceAccount:$APP_SA" \
    --role roles/secretmanager.secretAccessor --project "$PROJECT" >/dev/null
}
secret_from_env kavach-signing-key KAVACH_SIGNING_KEY
secret_from_env kavach-demo-staff-password KAVACH_DEMO_STAFF_PASSWORD
secret_from_env kavach-vapid-private-key KAVACH_VAPID_PRIVATE_KEY
# Optional: live WhatsApp through the Twilio sandbox (without it, alerts go to the demo outbox).
if grep -qE "^KAVACH_TWILIO_AUTH_TOKEN=.+" .env 2>/dev/null; then
  secret_from_env kavach-twilio-auth-token KAVACH_TWILIO_AUTH_TOKEN
fi
# Optional: live WhatsApp through Meta's WhatsApp Cloud API (preferred over Twilio when set).
if grep -qE "^KAVACH_META_ACCESS_TOKEN=.+" .env 2>/dev/null; then
  secret_from_env kavach-meta-access-token KAVACH_META_ACCESS_TOKEN
  secret_from_env kavach-meta-app-secret KAVACH_META_APP_SECRET
  secret_from_env kavach-meta-verify-token KAVACH_META_VERIFY_TOKEN
fi
# Optional: live email over SMTP (Gmail app password).
if grep -qE "^KAVACH_EMAIL_APP_PASSWORD=.+" .env 2>/dev/null; then
  secret_from_env kavach-email-app-password KAVACH_EMAIL_APP_PASSWORD
fi

echo "Model Armor template 'kavach-screen' (prompt injection / jailbreak; the malicious-URI filter"
echo "is not offered in $REGION), and the app's right to call it"
ARMOR_ENDPOINT="https://modelarmor.$REGION.rep.googleapis.com/"
CLOUDSDK_API_ENDPOINT_OVERRIDES_MODELARMOR="$ARMOR_ENDPOINT" gcloud model-armor templates describe \
  kavach-screen --location "$REGION" --project "$PROJECT" >/dev/null 2>&1 ||
  CLOUDSDK_API_ENDPOINT_OVERRIDES_MODELARMOR="$ARMOR_ENDPOINT" gcloud model-armor templates create \
    kavach-screen --location "$REGION" --project "$PROJECT" \
    --pi-and-jailbreak-filter-settings-enforcement=enabled \
    --pi-and-jailbreak-filter-settings-confidence-level=medium-and-above
gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$APP_SA" \
  --role roles/modelarmor.user --condition None --quiet >/dev/null

echo "Done. Next: scripts/deploy.sh"
