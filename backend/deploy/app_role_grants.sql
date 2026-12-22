-- Least-privilege grants for the runtime role of the API + MCP server.
--
-- Run as the database owner (the role that runs migrations), after creating the role WITH SQL so that it
-- is NOT a member of neon_superuser (Neon gives Console/API-created roles that membership):
--
--   CREATE ROLE twiggy_app LOGIN PASSWORD '<throwaway, then reset it in the Neon Console>';
--   psql "$OWNER_DIRECT_URL" -v ON_ERROR_STOP=1 -v app_role=twiggy_app -f deploy/app_role_grants.sql
--
-- Idempotent. The runtime role gets data access only: no DDL, no TRUNCATE, no ownership. Migrations and
-- the catalogue seed keep using the owner role. tests/test_deploy.py fails if a table is missing here,
-- so a migration that adds a table must add its grant too.

\set ON_ERROR_STOP on

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM :"app_role";
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM :"app_role";
REVOKE CREATE ON SCHEMA public FROM :"app_role";
GRANT USAGE ON SCHEMA public TO :"app_role";
GRANT CONNECT ON DATABASE :"DBNAME" TO :"app_role";

-- Catalogue and schema version: read-only. Prices and restaurant data cannot be changed by the app.
GRANT SELECT ON restaurants, dishes, cities, catalogue_imports, alembic_version TO :"app_role";

-- Accounts. Users are never deleted by the app (deleting a user cascades as the table owner).
GRANT SELECT, INSERT, UPDATE ON users, user_profiles, auth_tokens TO :"app_role";
GRANT SELECT, INSERT, UPDATE, DELETE ON addresses TO :"app_role";

-- Carts (UPDATE is also what SELECT ... FOR UPDATE needs).
GRANT SELECT, INSERT, UPDATE ON carts, checkout_previews TO :"app_role";
GRANT SELECT, INSERT, UPDATE, DELETE ON cart_items, cart_idempotency TO :"app_role";

-- Orders: append-only apart from the one cancellation the triggers allow. No DELETE.
GRANT SELECT, INSERT, UPDATE ON orders TO :"app_role";
GRANT SELECT, INSERT ON order_items, order_events TO :"app_role";
GRANT USAGE ON SEQUENCE order_events_id_seq TO :"app_role";

-- Genie conversations (Phase 4D). Deleting a conversation cascades to its turns and events as the table
-- owner, so the app needs DELETE only on conversations. Events are append-only; turns are updated once
-- when they finish. Chat restrictions are cleared by UPDATE, never deleted by the app.
GRANT SELECT, INSERT, UPDATE, DELETE ON conversations TO :"app_role";
GRANT SELECT, INSERT, UPDATE ON conversation_turns, chat_restrictions TO :"app_role";
GRANT SELECT, INSERT ON conversation_events TO :"app_role";
GRANT USAGE ON SEQUENCE conversation_events_id_seq TO :"app_role";
