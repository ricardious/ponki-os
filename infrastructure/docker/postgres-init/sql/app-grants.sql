-- Least-privilege grants for the application role. Run in the application database AS
-- ponki_migrator, the database owner (PostgreSQL >= 15: owner of schema public through
-- pg_database_owner). Idempotent. Shared by the local container and the Neon guide.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO ponki_app;
-- Objects created later by ponki_migrator (Alembic) are usable by ponki_app with DML only.
ALTER DEFAULT PRIVILEGES FOR ROLE ponki_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO ponki_app;
ALTER DEFAULT PRIVILEGES FOR ROLE ponki_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO ponki_app;
-- Objects that may already exist.
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO ponki_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO ponki_app;
