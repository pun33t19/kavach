#!/usr/bin/env bash
# Schedule the morning digest: Cloud Scheduler calls the app at 9:00 India time every day.
#
#   scripts/schedule-digest.sh
#
# Creates the kavach-scheduler service account (it has no roles: it only signs the identity token
# the app checks), creates or updates the Cloud Scheduler job, then tells kavach-app which account
# to trust. Safe to re-run. Updating kavach-app starts a new container, so the demo data resets;
# scripts/deploy.sh keeps the setting on later deploys.
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-asia-south1}"
JOB=kavach-morning-digest
AUDIENCE=kavach-morning-digest # must match kavach.bank.digest.AUDIENCE
SCHEDULER_SA="kavach-scheduler@${PROJECT}.iam.gserviceaccount.com"
[ -n "$PROJECT" ] || { echo "No project: run 'gcloud config set project <id>' or set PROJECT" >&2; exit 1; }

echo "1/4 Enabling Cloud Scheduler"
gcloud services enable cloudscheduler.googleapis.com --project "$PROJECT"

echo "2/4 Service account kavach-scheduler (no roles)"
gcloud iam service-accounts describe "$SCHEDULER_SA" --project "$PROJECT" >/dev/null 2>&1 ||
  gcloud iam service-accounts create kavach-scheduler --project "$PROJECT" \
    --display-name "Kavach morning digest scheduler"

APP_URL="$(gcloud run services describe kavach-app --project "$PROJECT" --region "$REGION" \
  --format 'value(status.url)')"
[ -n "$APP_URL" ] || { echo "kavach-app is not deployed yet: run scripts/deploy.sh first" >&2; exit 1; }

echo "3/4 Job $JOB: POST $APP_URL/api/jobs/morning-digest at 09:00 Asia/Kolkata"
FLAGS=(--project "$PROJECT" --location "$REGION" --schedule "0 9 * * *" --time-zone "Asia/Kolkata"
  --uri "$APP_URL/api/jobs/morning-digest" --http-method POST --attempt-deadline 180s
  --oidc-service-account-email "$SCHEDULER_SA" --oidc-token-audience "$AUDIENCE")
if gcloud scheduler jobs describe "$JOB" --project "$PROJECT" --location "$REGION" >/dev/null 2>&1; then
  gcloud scheduler jobs update http "$JOB" "${FLAGS[@]}"
else
  gcloud scheduler jobs create http "$JOB" "${FLAGS[@]}" \
    --description "Kavach morning digest: yesterday's numbers and a short summary"
fi

echo "4/4 Telling kavach-app to accept the scheduler's token (new revision: demo data resets)"
gcloud run services update kavach-app --project "$PROJECT" --region "$REGION" \
  --update-env-vars "KAVACH_SCHEDULER_SERVICE_ACCOUNT=$SCHEDULER_SA" --quiet

echo "Done. To run it now: gcloud scheduler jobs run $JOB --project $PROJECT --location $REGION"
