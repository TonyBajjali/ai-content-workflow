#!/bin/sh
# Loads the workflows of this folder into n8n, publishes them and starts n8n.
# The import runs only on the first start and after a workflow file has changed.
set -e
home=/home/node/.n8n
now=$(cat /workflows/*.json | sha256sum)

load() {
  n8n import:workflow --separate --input=/workflows
  n8n publish:workflow --id=acwErrorFlow0001
  n8n publish:workflow --id=acwContentFlow01
}

if [ ! -f "$home/loaded" ]; then
  # Creating the database means thousands of small writes, so do it in memory and copy the result.
  echo "First start: preparing the n8n database"
  (export N8N_USER_FOLDER=/prepare; load)
  cp -R /prepare/.n8n/. "$home/"
elif [ "$(cat "$home/loaded")" != "$now" ]; then
  echo "The workflow files have changed: loading them again"
  n8n unpublish:workflow --all
  load
fi
echo "$now" > "$home/loaded"
exec n8n start
