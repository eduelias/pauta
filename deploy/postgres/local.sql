-- `make run` on a laptop: the database pauta_local and the two logins decision 16 names after
-- it, with the local container's password. Run as the container's superuser; repeatable.
SELECT 'CREATE ROLE pauta_local_system LOGIN CREATEROLE PASSWORD ''pauta-dev'''
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'pauta_local_system') \gexec
SELECT 'CREATE ROLE pauta_local_app LOGIN NOINHERIT PASSWORD ''pauta-dev'''
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'pauta_local_app') \gexec
SELECT 'CREATE DATABASE pauta_local OWNER pauta_local_system'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'pauta_local') \gexec
