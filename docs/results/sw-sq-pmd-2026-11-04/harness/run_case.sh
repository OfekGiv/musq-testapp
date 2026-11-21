#!/usr/bin/env bash
# run_case.sh NAME "<responder args>" "<requester args>" [env for responder, e.g. MUSQ_BUILD=o3]
# Starts the responder here (danger51) via scripts/run.sh, waits for its ready lines, runs the
# requester on danger50 over ssh, stops ONLY the responder PID started here, prints a summary.
set -u
NAME=$1; RESP_ARGS=$2; REQ_ARGS=$3; RESP_ENV=${4:-}
REPO=/homes/ofekdg/musq-testapp
S=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
LOG=$S/logs/$NAME.resp.log; RLOG=$S/logs/$NAME.req.log
if pgrep -x musq-testapp >/dev/null || ssh danger50 pgrep -x musq-testapp >/dev/null; then
  echo "$NAME: a musq-testapp is already running (not mine), refusing"; exit 2
fi
# number of lcores = ready lines expected
NL=$(echo "$RESP_ARGS" | sed -n 's/.*--lcores \([0-9,-]*\).*/\1/p' | tr ',' '\n' | wc -l)
cd $REPO
env $RESP_ENV scripts/run.sh $RESP_ARGS > "$LOG" 2>&1 &
SUDO_PID=$!
for i in $(seq 1 120); do
  n=$(grep -c "entering main loop" "$LOG" 2>/dev/null || true)
  [[ "$n" -ge "$NL" ]] && break
  if ! kill -0 $SUDO_PID 2>/dev/null; then echo "$NAME: responder exited early"; tail -5 "$LOG"; exit 3; fi
  sleep 0.5
done
if [[ "$n" -lt "$NL" ]]; then echo "$NAME: responder not ready ($n/$NL)"; tail -5 "$LOG"; fi
CHILD=$(pgrep -P $SUDO_PID | head -1)
echo "$NAME: responder sudo=$SUDO_PID child=$CHILD ready ($n lcores); requester starting"
sleep 1
ssh danger50 "cd $REPO && scripts/run.sh --role requester $REQ_ARGS" > "$RLOG" 2>&1
echo "$NAME: requester done (rc=$?)"
sleep 1.5
sudo kill -INT $CHILD 2>/dev/null
for i in $(seq 1 60); do kill -0 $SUDO_PID 2>/dev/null || break; sleep 0.5; done
kill -0 $SUDO_PID 2>/dev/null && { echo "$NAME: responder still running, killing"; sudo kill -KILL $CHILD; }
wait $SUDO_PID 2>/dev/null
python3 "$S/summ.py" "$NAME" "$LOG" "$RLOG"
