#!/usr/bin/env bash
# Deploy the back-office agent (agents/kavach_back_office) to Agent Runtime. Ticket 12.
#
#   scripts/deploy-agent.sh                       # first deploy creates the runtime; re-runs update it
#   AGENT_REGION=asia-south1 scripts/deploy-agent.sh
#
# AGENT_REGION must suit the Gemini Enterprise app it is registered in: an app in "us" takes only
# us-* regions, an app in "eu" only europe-*, a "global" app any region. Workflow Builder schedules
# need a multi-region app (us or eu), so the default is us-central1. The agent reads case data from
# the Kavach app in asia-south1 and calls Gemini on the global endpoint wherever it runs.
#
# Needs: scripts/gcp-setup.sh and scripts/deploy.sh run first (the app must be deployed), gcloud
# signed in as a project owner, and KAVACH_SIGNING_KEY in .env (the same key as in Secret Manager).
# The agent's credential is minted here and piped straight into Secret Manager: never printed.
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
APP_REGION="${APP_REGION:-asia-south1}"
AGENT_REGION="${AGENT_REGION:-us-central1}"
AGENT_SA="kavach-agent@${PROJECT}.iam.gserviceaccount.com"
SECRET=kavach-agent-token
DISPLAY_NAME="Kavach back office"
DESCRIPTION="Read-only assistant for the fraud team: Kavach cases and holds, the daily digest and the scam-trend brief. Cannot hold, release or move money."
SDK='google-cloud-agentplatform[agent-engines]>=2.2,<3'
[ -n "$PROJECT" ] || { echo "No project: run 'gcloud config set project <id>' or set PROJECT" >&2; exit 1; }
echo "Project $PROJECT, agent region $AGENT_REGION"

echo "1/5 APIs"
gcloud services enable aiplatform.googleapis.com secretmanager.googleapis.com \
  cloudbuild.googleapis.com iam.googleapis.com --project "$PROJECT"

echo "2/5 Service account kavach-agent (least privilege: Gemini + its own credential, nothing else)"
gcloud iam service-accounts describe "$AGENT_SA" --project "$PROJECT" >/dev/null 2>&1 ||
  gcloud iam service-accounts create kavach-agent --display-name "Kavach back-office agent" \
    --project "$PROJECT"
for role in roles/aiplatform.user roles/logging.logWriter; do
  gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$AGENT_SA" \
    --role "$role" --condition None --quiet >/dev/null
done

echo "3/5 Agent credential into Secret Manager ($SECRET, 30 days, read-only role)"
env_key="$(grep -E '^KAVACH_SIGNING_KEY=' .env 2>/dev/null | cut -d= -f2- || true)"
live_key="$(gcloud secrets versions access latest --secret kavach-signing-key --project "$PROJECT")"
[ -n "$env_key" ] && [ "$env_key" = "$live_key" ] || {
  echo "KAVACH_SIGNING_KEY in .env differs from Secret Manager: the app would refuse the credential" >&2
  exit 1
}
gcloud secrets describe "$SECRET" --project "$PROJECT" >/dev/null 2>&1 ||
  gcloud secrets create "$SECRET" --replication-policy automatic --project "$PROJECT" >/dev/null
uv run --quiet kavach-agent-token --days 30 |
  gcloud secrets versions add "$SECRET" --data-file - --project "$PROJECT" >/dev/null
# Only the agent's service account may read it.
gcloud secrets add-iam-policy-binding "$SECRET" --member "serviceAccount:$AGENT_SA" \
  --role roles/secretmanager.secretAccessor --project "$PROJECT" >/dev/null

echo "4/5 Kavach app URL"
APP_URL="$(gcloud run services describe kavach-app --project "$PROJECT" --region "$APP_REGION" \
  --format 'value(status.url)')"
[ -n "$APP_URL" ] || { echo "kavach-app is not deployed: run scripts/deploy.sh first" >&2; exit 1; }
echo "  $APP_URL"

echo "5/5 Deploying to Agent Runtime (builds a container; takes a few minutes)"
API="https://$AGENT_REGION-aiplatform.googleapis.com/v1/projects/$PROJECT/locations/$AGENT_REGION"
runtime_name() {
  curl -fsS -H "Authorization: Bearer $(gcloud auth print-access-token)" \
    "$API/reasoningEngines" | DISPLAY_NAME="$DISPLAY_NAME" python3 -c '
import json, os, sys
names = [e["name"] for e in json.load(sys.stdin).get("reasoningEngines", [])
         if e.get("displayName") == os.environ["DISPLAY_NAME"]]
print(names[0] if names else "")'
}
EXISTING="$(runtime_name)"
CONFIG="$(mktemp -d)/agent_engine_config.json"
cat >"$CONFIG" <<JSON
{
  "env_vars": {
    "KAVACH_API_URL": "$APP_URL",
    "KAVACH_AGENT_TOKEN": {"secret": "$SECRET", "version": "latest"}
  },
  "min_instances": 1,
  "max_instances": 2
}
JSON
args=(--project "$PROJECT" --region "$AGENT_REGION" --display_name "$DISPLAY_NAME"
  --description "$DESCRIPTION" --service_account "$AGENT_SA" --python_version 3.12
  --agent_engine_config_file "$CONFIG")
if [ -n "$EXISTING" ]; then
  echo "  updating ${EXISTING##*/}"
  args+=(--agent_engine_id "${EXISTING##*/}")
fi
uv run --quiet --with "$SDK" adk deploy agent_engine "${args[@]}" "$PWD/agents/kavach_back_office"

RUNTIME="$(runtime_name)"
echo "Agent Runtime: $RUNTIME"
echo "Next: register it in the Gemini Enterprise app (docs/learn/15-back-office-agent.md), or"
echo "      GE_APP_ID=<app id> GE_LOCATION=us scripts/register-agent.sh"
