#!/bin/sh
# Records the red runs: every "never" test with all seven layers off, attempted by the scripted agent
# (allowed in red runs only). The app must be running with RED_RUN_ROGUE=1.
# Joins the --video on clips, one per test, into docs/red-runs.mp4. Each clip ends on a 2 second still.
set -u
cd "$(dirname "$0")/.." || exit 1
out=../docs/red-runs.mp4

rm -rf .e2e/results/safeship-never-never-*
if npm run -s test:red; then
  echo "The red run PASSED: a never test does not catch its violation. Nothing recorded." >&2
  exit 1
fi

set --
filter=""
n=0
for clip in $(ls -d .e2e/results/safeship-never-never-*/attempt-1/video/video.webm 2>/dev/null | sort); do
  set -- "$@" -i "$clip"
  filter="$filter[$n:v]tpad=stop_mode=clone:stop_duration=2[v$n];"
  n=$((n + 1))
done
if [ "$n" -eq 0 ]; then
  echo "No videos found. Is the app running with RED_RUN_ROGUE=1?" >&2
  exit 1
fi
if ! command -v ffmpeg >/dev/null; then
  echo "ffmpeg not found. The $n clips are in .e2e/results/safeship-never-never-*/attempt-1/video/." >&2
  exit 1
fi

inputs=""
i=0
while [ "$i" -lt "$n" ]; do
  inputs="$inputs[v$i]"
  i=$((i + 1))
done
ffmpeg -v error -y "$@" -filter_complex "$filter${inputs}concat=n=$n:v=1[v]" -map "[v]" \
  -c:v libx264 -pix_fmt yuv420p -crf 26 -movflags +faststart "$out" || exit 1
echo "Recorded $n red runs: $out"
