-- Security checks; run as the database owner before granting BI access.
-- Tables without RLS (must be empty).
SELECT c.relname AS table_without_rls
FROM pg_class c
WHERE c.relnamespace = 'public'::regnamespace
  AND c.relkind IN ('r', 'p') AND NOT c.relrowsecurity
ORDER BY 1;

SELECT relname AS view_without_row_security, relkind
FROM pg_class
WHERE relnamespace = 'public'::regnamespace AND relkind IN ('v', 'm')
ORDER BY 1;

-- Ownership links across advisors (must be empty).
SELECT 'account_ownership' AS relation, o.account_id AS parent_id, o.client_id
FROM public.account_ownership o
JOIN public.accounts a ON a.id = o.account_id
JOIN public.clients c ON c.id = o.client_id
WHERE a.advisor_id <> c.advisor_id
UNION ALL
SELECT 'asset_ownership', o.asset_id, o.client_id
FROM public.asset_ownership o
JOIN public.assets a ON a.id = o.asset_id
JOIN public.clients c ON c.id = o.client_id
WHERE a.advisor_id <> c.advisor_id
UNION ALL
SELECT 'liability_ownership', o.liability_id, o.client_id
FROM public.liability_ownership o
JOIN public.liabilities a ON a.id = o.liability_id
JOIN public.clients c ON c.id = o.client_id
WHERE a.advisor_id <> c.advisor_id;

-- All policies.
SELECT tablename, policyname, permissive, roles, cmd, qual, with_check
FROM pg_policies WHERE schemaname = 'public'
ORDER BY tablename, policyname;

-- Policies on the login tables.
SELECT tablename, policyname, cmd, qual, with_check
FROM pg_policies
WHERE schemaname = 'public' AND tablename IN ('user_credentials', 'user_sessions');

-- Tables visible to BI other than rpt_* (must be empty).
SELECT c.relname AS table_visible_to_bi
FROM pg_class c
WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')
  AND c.relname NOT LIKE 'rpt\_%'
  AND NOT EXISTS (SELECT 1 FROM pg_policies p
                  WHERE p.schemaname = 'public' AND p.tablename = c.relname
                    AND p.policyname = 'api_only' AND p.permissive = 'RESTRICTIVE'
                    AND p.qual = '(SESSION_USER = ''app_backend''::name)')
ORDER BY 1;

-- Input rules not yet validated.
SELECT c.conrelid::regclass AS relation, c.conname AS rule
FROM pg_constraint c
WHERE c.connamespace = 'public'::regnamespace AND NOT c.convalidated
ORDER BY 1, 2;

-- SECURITY DEFINER routines.
SELECT p.oid::regprocedure AS routine, r.rolname AS owner, p.proconfig
FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner
WHERE p.pronamespace = 'public'::regnamespace AND p.prosecdef
  AND p.proname NOT IN ('current_advisor_id', 'current_service_admin', 'app_login_user',
                        'clients_active_changed', 'refresh_my_reports', 'client_report_deleted',
                        'flow_type_direction_allowed');

-- Roles used by the API and BI.
SELECT r.rolname, r.rolsuper, r.rolbypassrls, r.rolcreaterole
FROM pg_roles r
WHERE r.rolname = 'app_backend'
   OR r.rolname IN (SELECT db_role FROM public.users WHERE db_role IS NOT NULL);

SELECT r.rolname AS login, owner.rolname AS privileged_role
FROM pg_roles r CROSS JOIN pg_roles owner
WHERE (r.rolname = 'app_backend' OR r.rolname IN (SELECT db_role FROM public.users))
  AND pg_has_role(r.oid, owner.oid, 'MEMBER')
  AND (owner.rolsuper OR owner.rolbypassrls OR owner.rolcreaterole
       OR owner.oid IN (
            SELECT relowner FROM pg_class WHERE relnamespace = 'public'::regnamespace
       ));

-- CREATE on schema public (must be empty).
SELECT r.rolname AS role_with_create_on_public
FROM pg_roles r
WHERE has_schema_privilege(r.oid, 'public', 'CREATE')
  AND NOT r.rolsuper AND r.rolname !~ '^pg_'
  AND NOT pg_has_role(r.oid, (SELECT relowner FROM pg_class
                              WHERE oid = 'public.clients'::regclass), 'USAGE')
ORDER BY 1;

SELECT p.oid::regprocedure AS foreign_routine_in_public, r.rolname AS owner
FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner
WHERE p.pronamespace = 'public'::regnamespace AND NOT r.rolsuper
  AND NOT pg_has_role(p.proowner, (SELECT relowner FROM pg_class
                                    WHERE oid = 'public.clients'::regclass), 'USAGE')
ORDER BY 1;

-- Privileges RLS does not cover (must be false / 0).
SELECT r.rolname,
       has_schema_privilege(r.oid, 'public', 'CREATE') AS create_public,
       (SELECT count(*) FROM pg_class c
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
          AND (has_table_privilege(r.oid, c.oid, 'TRUNCATE')
            OR has_table_privilege(r.oid, c.oid, 'TRIGGER')
            OR has_table_privilege(r.oid, c.oid, 'REFERENCES'))) AS risky_tables
FROM pg_roles r
WHERE r.rolname = 'app_backend'
   OR r.rolname IN (SELECT db_role FROM public.users WHERE db_role IS NOT NULL);

-- Data columns with planner statistics (must be empty).
SELECT s.tablename, s.attname AS column_with_statistics
FROM pg_stats s
JOIN pg_class c ON c.relnamespace = 'public'::regnamespace AND c.relname = s.tablename
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = s.attname
WHERE s.schemaname = 'public' AND a.attstattarget = 0
ORDER BY 1, 2;
