#!/bin/bash
set -euo pipefail

CH_USER="${CLICKHOUSE_USER:-langfuse}"
CH_DB="${CLICKHOUSE_DB:-langfuse}"

clickhouse-client -n <<-EOSQL
    CREATE DATABASE IF NOT EXISTS ${CH_DB};
    GRANT ALL ON ${CH_DB}.* TO ${CH_USER};
    GRANT SELECT ON system.parts TO ${CH_USER};
    GRANT SELECT ON system.mutations TO ${CH_USER};
EOSQL
