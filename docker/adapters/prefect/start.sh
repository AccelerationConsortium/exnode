#!/bin/bash
# Serve every ExNode flow, and die if any of them dies.
#
# Each flow file calls prefect.serve(), which blocks: it registers that file's
# deployments and then polls for runs. A flow whose process is not running is
# not served at all -- Prefect accepts the run and nothing ever picks it up.
#
# A container lives or dies with its FOREGROUND process, and `set -e` does not
# apply to background jobs, so a flow started in the background can crash and
# leave the container looking healthy with its flows silently unserved.
#
# So: start every flow in the background and `wait -n`, which returns as soon as
# ANY child exits. Then take the rest down and exit non-zero, letting Docker's
# restart policy do its job. A dead flow becomes a restarting container -- loud,
# which is the whole point.
set -uo pipefail

# APP_DIR exists so the script can be exercised outside the image; the
# container never sets it and gets /app.
cd "${APP_DIR:-/app}"

FLOWS=(
    centrifuge_spin_flow
)

pids=()
for flow in "${FLOWS[@]}"; do
    echo "Starting ${flow}..."
    python "flows/${flow}.py" &
    pids+=("$!")
done
echo "Serving ${#pids[@]} ExNode flow process(es); container exits if any of them does."

wait -n
status=$?
echo "A flow process exited (status ${status}). Shutting down the rest."

for pid in "${pids[@]}"; do
    kill "${pid}" 2>/dev/null || true
done
wait 2>/dev/null || true

# Always non-zero: a serving process exiting is abnormal even at status 0, and
# the container must not look like a clean shutdown.
if [ "${status}" -eq 0 ]; then
    status=1
fi
exit "${status}"
