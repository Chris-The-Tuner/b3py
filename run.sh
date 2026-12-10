#!/bin/sh
# Start b3py with the default configuration
cd "$(dirname "$0")" && exec python3 -m b3 -c conf/b3.json "$@"
