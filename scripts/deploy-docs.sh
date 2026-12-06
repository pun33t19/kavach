#!/usr/bin/env bash
# Build the documentation site and deploy it to Cloud Run as the public kavach-docs service
# (static files behind nginx). Independent of the app: deploying the docs never resets demo data.
set -euo pipefail

PROJECT="${KAVACH_GCP_PROJECT:-kavach-godofcode}"
REGION="${REGION:-asia-south1}"
cd "$(dirname "$0")/.."

python3 docs/site/build.py
gcloud run deploy kavach-docs --project "$PROJECT" --region "$REGION" \
  --source docs/site/dist --port 8080 --allow-unauthenticated \
  --min-instances 0 --max-instances 2 --cpu 1 --memory 256Mi --quiet
gcloud run services describe kavach-docs --project "$PROJECT" --region "$REGION" \
  --format 'value(status.url)'
