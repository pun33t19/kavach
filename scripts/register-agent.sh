#!/usr/bin/env bash
# Register the deployed back-office agent in a Gemini Enterprise app. Ticket 12.
#
#   GE_APP_ID=<app id> GE_LOCATION=us scripts/register-agent.sh
#
# The app is made by a person in the Google Cloud console (Gemini Enterprise > Create app), on a
# Gemini Enterprise licence or trial; this script cannot make it. GE_LOCATION is the app's
# location (global, us or eu). Re-running updates the registration instead of adding a second one.
# The same can be done in the console: Gemini Enterprise > the app > Agents > Add agent >
# "Custom agent via Agent Runtime", then paste the Agent Runtime resource name.
#
# Needs: scripts/deploy-agent.sh run first, and the Gemini Enterprise Admin role.
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PROJECT:-$(gcloud config get-value project 2>/dev/null)}"
AGENT_REGION="${AGENT_REGION:-us-central1}"
GE_LOCATION="${GE_LOCATION:-us}"
GE_APP_ID="${GE_APP_ID:?Set GE_APP_ID to the Gemini Enterprise app id (console: the app > Overview)}"
DISPLAY_NAME="Kavach back office"
DESCRIPTION="Kavach fraud-team assistant. Use it for questions about Kavach cases and holds (for example \"show today's Kavach holds\"), one case's scam signals and cited advisories, the daily Kavach digest and the weekly scam-trend brief. Read-only: it cannot hold, release or move money."

case "$GE_LOCATION:$AGENT_REGION" in
  global:*|us:us-*|eu:europe-*) ;;
  *) echo "An app in '$GE_LOCATION' cannot use an agent in $AGENT_REGION" >&2; exit 1 ;;
esac
if [ "$GE_LOCATION" = global ]; then HOST=https://discoveryengine.googleapis.com
else HOST="https://$GE_LOCATION-discoveryengine.googleapis.com"; fi

echo "1/3 Discovery Engine API (Gemini Enterprise runs on it)"
gcloud services enable discoveryengine.googleapis.com --project "$PROJECT"

TOKEN="$(gcloud auth print-access-token)"
call() {  # method url [json body]
  curl -fsS -X "$1" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
    -H "X-Goog-User-Project: $PROJECT" "$2" ${3:+--data "$3"}
}

echo "2/3 Finding the agent in Agent Runtime ($AGENT_REGION)"
RUNTIME="$(call GET "https://$AGENT_REGION-aiplatform.googleapis.com/v1/projects/$PROJECT/locations/$AGENT_REGION/reasoningEngines" |
  DISPLAY_NAME="$DISPLAY_NAME" python3 -c '
import json, os, sys
names = [e["name"] for e in json.load(sys.stdin).get("reasoningEngines", [])
         if e.get("displayName") == os.environ["DISPLAY_NAME"]]
print(names[0] if names else "")')"
[ -n "$RUNTIME" ] || { echo "No '$DISPLAY_NAME' runtime: run scripts/deploy-agent.sh" >&2; exit 1; }
echo "  $RUNTIME"

echo "3/3 Registering in Gemini Enterprise app $GE_APP_ID ($GE_LOCATION)"
AGENTS="$HOST/v1alpha/projects/$PROJECT/locations/$GE_LOCATION/collections/default_collection/engines/$GE_APP_ID/assistants/default_assistant/agents"
BODY="$(DISPLAY_NAME="$DISPLAY_NAME" DESCRIPTION="$DESCRIPTION" RUNTIME="$RUNTIME" python3 -c '
import json, os
print(json.dumps({
    "displayName": os.environ["DISPLAY_NAME"],
    "description": os.environ["DESCRIPTION"],
    "adkAgentDefinition": {"provisionedReasoningEngine": {"reasoningEngine": os.environ["RUNTIME"]}},
}))')"
EXISTING="$(call GET "$AGENTS" | DISPLAY_NAME="$DISPLAY_NAME" python3 -c '
import json, os, sys
names = [a["name"] for a in json.load(sys.stdin).get("agents", [])
         if a.get("displayName") == os.environ["DISPLAY_NAME"]]
print(names[0] if names else "")')"
if [ -n "$EXISTING" ]; then
  call PATCH "$HOST/v1alpha/$EXISTING" "$BODY" >/dev/null
  echo "  updated $EXISTING"
else
  call POST "$AGENTS" "$BODY" | python3 -c 'import json, sys; print("  registered", json.load(sys.stdin)["name"])'
fi
echo "Try it: open the Gemini Enterprise app, pick 'Kavach back office' under Agents and ask"
echo "        \"show today's Kavach holds\"."
