#!/bin/sh
# Runs once, on first initialisation of the local data volume (docker-entrypoint-initdb.d).
# Mirrors the role model documented for Neon (infrastructure/docs/neon.md):
#   ponki            superuser of the container; owns ponki_test (disposable test database)
#   ponki_migrator   owns ponki_dev and its schema; runs Alembic (DDL)
#   ponki_app        DML only on objects created by ponki_migrator
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v migrator_pw="$PONKI_MIGRATOR_PASSWORD" -v app_pw="$PONKI_APP_PASSWORD" <<'SQL'
CREATE ROLE ponki_migrator LOGIN PASSWORD :'migrator_pw';
CREATE ROLE ponki_app LOGIN PASSWORD :'app_pw';
CREATE DATABASE ponki_dev OWNER ponki_migrator;
REVOKE ALL ON DATABASE ponki_dev FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE ponki_dev TO ponki_app;
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname ponki_dev <<'SQL'
SET ROLE ponki_migrator;
\i /docker-entrypoint-initdb.d/sql/app-grants.sql
SQL
