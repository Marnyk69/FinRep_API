-- Spustit jako vlastník DB před poskytnutím BI přístupu.
-- První dvě kontroly musí vrátit prázdný výsledek.
SELECT c.relname AS table_without_rls
FROM pg_class c
WHERE c.relnamespace = 'public'::regnamespace
  AND c.relkind IN ('r', 'p') AND NOT c.relrowsecurity
ORDER BY 1;

SELECT relname AS view_without_row_security, relkind
FROM pg_class
WHERE relnamespace = 'public'::regnamespace AND relkind IN ('v', 'm')
ORDER BY 1;

-- Vlastnické vazby musí spojovat data stejného poradce (také u starších dat).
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

-- Přehled všech politik: zkontrolovat zejména starší povolující politiky.
SELECT tablename, policyname, permissive, roles, cmd, qual, with_check
FROM pg_policies WHERE schemaname = 'public'
ORDER BY tablename, policyname;

-- Přihlašovací tabulky nesmí mít politiku pro poradce ani pro BI.
-- Očekáváno pouze backend_auth a api_only, obě s podmínkou session_user = app_backend.
SELECT tablename, policyname, cmd, qual, with_check
FROM pg_policies
WHERE schemaname = 'public' AND tablename IN ('user_credentials', 'user_sessions');

-- Přímý přístup (BI) smí číst jen výstupy rpt_*: každá jiná tabulka musí mít
-- restriktivní pravidlo api_only z upgrade.sql. Musí vrátit prázdný výsledek;
-- jinak spusťte znovu upgrade.sql.
SELECT c.relname AS table_visible_to_bi
FROM pg_class c
WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')
  AND c.relname NOT LIKE 'rpt\_%'
  AND NOT EXISTS (SELECT 1 FROM pg_policies p
                  WHERE p.schemaname = 'public' AND p.tablename = c.relname
                    AND p.policyname = 'api_only' AND p.permissive = 'RESTRICTIVE'
                    AND p.qual = '(SESSION_USER = ''app_backend''::name)')
ORDER BY 1;

-- Pravidla vstupu, která stávající data porušují: upgrade.sql je nechal
-- NOT VALID (platí jen pro nové a měněné řádky). Po opravě dat znovu spustit
-- upgrade.sql; výsledek má být prázdný.
SELECT c.conrelid::regclass AS relation, c.conname AS rule
FROM pg_constraint c
WHERE c.connamespace = 'public'::regnamespace AND NOT c.convalidated
ORDER BY 1, 2;

-- Neočekávané SECURITY DEFINER rutiny vyžadují individuální kontrolu.
SELECT p.oid::regprocedure AS routine, r.rolname AS owner, p.proconfig
FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner
WHERE p.pronamespace = 'public'::regnamespace AND p.prosecdef
  AND p.proname NOT IN ('current_advisor_id', 'current_service_admin', 'app_login_user',
                        'clients_active_changed', 'refresh_my_reports', 'client_report_deleted',
                        'flow_type_direction_allowed');

-- Kontrola rolí používaných API/BI. Privilegované členství musí být prázdné.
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

-- Právo CREATE ve schématu public omezte na vlastníka tabulek a jeho členy.
-- PostgreSQL 13 ho ve výchozím stavu dává všem (PUBLIC). Kdo ho má, může do
-- public přidat funkci, kterou pak s právy vlastníka spustí přepočet výstupů
-- (refresh_metrics / refresh_reports), a tím obejít RLS.
-- Oba dotazy musí vrátit prázdný výsledek. Přepočet se jinak odmítne spustit.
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

-- Práva API a BI, která RLS neohlídá. Všechny sloupce musí být false / 0:
-- TRUNCATE maže bez ohledu na RLS, TRIGGER a CREATE umožňují podstrčit kód,
-- který pak spustí vlastník.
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

-- Datové sloupce nemají mít statistiky plánovače (upgrade.sql): EXPLAIN by
-- jinak prozrazoval rozložení cizích hodnot. Musí vrátit prázdný výsledek;
-- zbylé řádky zmizí po opětovném spuštění upgrade.sql.
SELECT s.tablename, s.attname AS column_with_statistics
FROM pg_stats s
JOIN pg_class c ON c.relnamespace = 'public'::regnamespace AND c.relname = s.tablename
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = s.attname
WHERE s.schemaname = 'public' AND a.attstattarget = 0
ORDER BY 1, 2;
