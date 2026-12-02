-- Least-privilege grants for the application role. Run in the application database AS
-- ponki_migrator, the database owner (PostgreSQL >= 15: owner of schema public through
-- pg_database_owner). Idempotent. Shared by the local container and the Neon guide.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO ponki_app;
-- Table privileges are granted one by one by the migrations (`-x app_role=ponki_app`). No
-- default or blanket table grants here: they silently widened the role (fixed by 0003).
ALTER DEFAULT PRIVILEGES FOR ROLE ponki_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO ponki_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO ponki_app;
