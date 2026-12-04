#!/bin/bash
# FX30 (firmware 6.01): Put back ddxbase_fx30_v1 (E17 atomic commit word restored first, then D17 cave zeroed).
cd "$(dirname "$0")" || exit 1
exec "$PWD/run.sh" apply ddxbase-putback "$@"
