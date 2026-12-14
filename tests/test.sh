#!/bin/bash
set -euo pipefail

mkdir -p /logs/verifier
chmod 0700 /tests /logs/verifier
set +e
/usr/local/bin/python3 -I /tests/test_outputs.py
if [ $? -eq 0 ]; then
  echo 1 > /logs/verifier/reward.txt
  echo '{"reward": 1.0, "resolved": 1}' > /logs/verifier/reward.json
else
  echo 0 > /logs/verifier/reward.txt
  echo '{"reward": 0.0, "resolved": 0}' > /logs/verifier/reward.json
fi
