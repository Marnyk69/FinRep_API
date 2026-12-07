-- =========================================================
-- Small upgrades and rules for all tables (PostgreSQL 13).
-- Run as the table owner as the last script.
-- =========================================================
BEGIN;

DO $$
BEGIN
    IF (SELECT data_type FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'account_product_flows'
          AND column_name = 'flow_type_id') <> 'bigint' THEN
        ALTER TABLE public.account_product_flows ALTER COLUMN flow_type_id TYPE BIGINT;
    END IF;
END $$;

-- Case-insensitive unique e-mail.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.users GROUP BY lower(email) HAVING count(*) > 1) THEN
        RAISE WARNING 'users: existují e-maily lišící se jen velikostí písmen, index users_email_lower_uq nevytvořen';
    ELSE
        CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_uq ON public.users (lower(email));
    END IF;
END $$;


-- ---------------------------------------------------------
-- The API input rules enforced in the database as well.
-- ---------------------------------------------------------
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT * FROM (VALUES
            ('account_product_valuations', 'valuation_date_valid', 'valuation_date BETWEEN DATE ''1900-01-01'' AND CURRENT_DATE + 1'),
            ('account_product_flows',      'flow_date_valid',      'flow_date BETWEEN DATE ''1900-01-01'' AND CURRENT_DATE + 1'),
            ('account_products',           'takeover_date_valid',  'takeover_date BETWEEN DATE ''1900-01-01'' AND CURRENT_DATE + 1'),
            ('exchange_rates',             'rate_date_valid',      'rate_date BETWEEN DATE ''1900-01-01'' AND CURRENT_DATE + 1'),
            ('asset_valuations',           'valuation_date_valid', 'valuation_date BETWEEN DATE ''1900-01-01'' AND CURRENT_DATE + 1'),
            ('liability_balances',         'balance_date_valid',   'balance_date BETWEEN DATE ''1900-01-01'' AND CURRENT_DATE + 1'),
            ('assets',                     'purchase_date_valid',  'purchase_date BETWEEN DATE ''1900-01-01'' AND CURRENT_DATE + 1'),
            ('accounts',                   'opened_at_valid',      'opened_at BETWEEN DATE ''1900-01-01'' AND CURRENT_DATE + 1'),
            ('clients',                    'birth_date_valid',     'birth_date BETWEEN DATE ''1900-01-01'' AND CURRENT_DATE + 1'),
            ('products',                   'aum_date_valid',       'aum_date BETWEEN DATE ''1900-01-01'' AND CURRENT_DATE + 1'),
            ('product_region_weights',     'as_of_date_valid',     'as_of_date BETWEEN DATE ''1900-01-01'' AND CURRENT_DATE + 1'),
            ('product_currency_weights',   'as_of_date_valid',     'as_of_date BETWEEN DATE ''1900-01-01'' AND CURRENT_DATE + 1'),
            ('product_subclass_weights',   'as_of_date_valid',     'as_of_date BETWEEN DATE ''1900-01-01'' AND CURRENT_DATE + 1'),
            ('account_products', 'dates_valid', 'start_date BETWEEN DATE ''1900-01-01'' AND DATE ''2200-12-31''
                                                 AND end_date BETWEEN DATE ''1900-01-01'' AND DATE ''2200-12-31'''),
            ('liabilities',      'dates_valid', 'start_date BETWEEN DATE ''1900-01-01'' AND DATE ''2200-12-31''
                                                 AND maturity_date BETWEEN DATE ''1900-01-01'' AND DATE ''2200-12-31''
                                                 AND fixation_end_date BETWEEN DATE ''1900-01-01'' AND DATE ''2200-12-31''
                                                 AND maturity_date >= start_date AND fixation_end_date >= start_date'),
            ('products',         'dates_valid', 'valid_from BETWEEN DATE ''1900-01-01'' AND DATE ''2200-12-31''
                                                 AND valid_to BETWEEN DATE ''1900-01-01'' AND DATE ''2200-12-31'''),
            ('account_product_valuations', 'value_valid',    'value >= 0 AND value < 1e24'),
            ('account_product_flows',      'value_valid',    'abs(value) < 1e24'),
            ('account_products',           'amounts_valid',  'takeover_value < 1e24 AND one_time_investment < 1e24
                                                              AND regular_investment < 1e24 AND entry_fee < 1e24'),
            ('exchange_rates',             'rate_valid',     'rate < 1e24'),
            ('asset_valuations',           'value_valid',    'value < 1e24'),
            ('assets',                     'purchase_value_valid', 'purchase_value >= 0 AND purchase_value < 1e24'),
            ('liabilities',                'amounts_valid',  'principal_amount < 1e24
                                                              AND interest_rate >= 0 AND interest_rate < 1e24
                                                              AND monthly_payment >= 0 AND monthly_payment < 1e24'),
            ('liability_balances',         'balance_valid',  'balance < 1e24')
        ) AS v(tbl, name, cond)
    LOOP
        EXECUTE format('ALTER TABLE public.%I DROP CONSTRAINT IF EXISTS %I', r.tbl, r.tbl || '_' || r.name);
        EXECUTE format('ALTER TABLE public.%I ADD CONSTRAINT %I CHECK (%s) NOT VALID',
                       r.tbl, r.tbl || '_' || r.name, r.cond);
        BEGIN
            EXECUTE format('ALTER TABLE public.%I VALIDATE CONSTRAINT %I', r.tbl, r.tbl || '_' || r.name);
        EXCEPTION WHEN check_violation THEN
            RAISE WARNING '%: stávající řádky porušují %, omezení platí jen pro nové a měněné řádky',
                r.tbl, r.tbl || '_' || r.name;
        END;
    END LOOP;
END $$;

-- Flows that enter the calculation must be positive.
CREATE OR REPLACE FUNCTION public.flow_value_positive() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.value <= 0 AND EXISTS (SELECT 1 FROM public.flow_types t
                                  WHERE t.id = NEW.flow_type_id AND t.direction <> 'none') THEN
        RAISE EXCEPTION 'Tok, který vstupuje do výpočtu, musí mít kladnou částku'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS flow_value_positive ON public.account_product_flows;
CREATE TRIGGER flow_value_positive BEFORE INSERT OR UPDATE OF value, flow_type_id
    ON public.account_product_flows
    FOR EACH ROW EXECUTE FUNCTION public.flow_value_positive();

CREATE OR REPLACE FUNCTION public.flow_type_direction_allowed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.direction <> 'none' AND EXISTS (SELECT 1 FROM public.account_product_flows f
                                           WHERE f.flow_type_id = NEW.id AND f.value <= 0) THEN
        RAISE EXCEPTION 'Druh toku má záporné nebo nulové toky, do výpočtu ho zařadit nejde'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS flow_type_direction_allowed ON public.flow_types;
CREATE TRIGGER flow_type_direction_allowed BEFORE UPDATE OF direction ON public.flow_types
    FOR EACH ROW EXECUTE FUNCTION public.flow_type_direction_allowed();

-- Report existing flows that break the rule.
DO $$
DECLARE l_count BIGINT;
BEGIN
    SELECT count(*) INTO l_count
    FROM public.account_product_flows f
    JOIN public.flow_types t ON t.id = f.flow_type_id
    WHERE t.direction <> 'none' AND f.value <= 0;
    IF l_count > 0 THEN
        RAISE WARNING 'account_product_flows: toky vstupující do výpočtu se zápornou nebo nulovou částkou: %', l_count;
    END IF;
END $$;


-- ---------------------------------------------------------
-- Direct database access (BI) sees only the rpt_* outputs.
-- ---------------------------------------------------------
DO $$
DECLARE t TEXT;
BEGIN
    FOR t IN SELECT c.relname FROM pg_class c
             WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')
               AND c.relname NOT LIKE 'rpt\_%'
             ORDER BY 1
    LOOP
        EXECUTE format('DROP POLICY IF EXISTS api_only ON public.%I', t);
        EXECUTE format('CREATE POLICY api_only ON public.%I AS RESTRICTIVE FOR ALL
                        USING (session_user = ''app_backend'')
                        WITH CHECK (session_user = ''app_backend'')', t);
    END LOOP;
END $$;


-- ---------------------------------------------------------
-- No planner statistics on data columns.
-- ---------------------------------------------------------
DO $$
DECLARE r RECORD;
BEGIN
    FOR r IN
        SELECT c.oid::regclass AS tab, a.attname AS col, a.attstattarget,
               format_type(a.atttypid, a.atttypmod) AS typ,
               EXISTS (SELECT 1 FROM pg_stats s
                       WHERE s.schemaname = 'public' AND s.tablename = c.relname
                         AND s.attname = a.attname) AS has_stats
        FROM pg_class c
        JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
        WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
          AND c.relname NOT IN ('currencies', 'exchange_rates', 'account_types', 'product_classes',
                                'regions', 'asset_classes', 'asset_subclasses', 'liability_types',
                                'flow_types', 'product_subclasses', 'index_series', 'index_returns')
          AND (NOT EXISTS (SELECT 1 FROM pg_index i
                           WHERE i.indrelid = c.oid AND a.attnum = ANY (i.indkey))
               OR (c.relname, a.attname) IN (('accounts', 'account_number'), ('products', 'isin'),
                                             ('institutions', 'name'), ('buckets', 'name')))
        ORDER BY 1, a.attnum
    LOOP
        IF r.attstattarget IS DISTINCT FROM 0 THEN
            EXECUTE format('ALTER TABLE %s ALTER COLUMN %I SET STATISTICS 0', r.tab, r.col);
        END IF;
        IF r.has_stats THEN
            BEGIN
                EXECUTE format('ALTER TABLE %s ALTER COLUMN %I TYPE %s', r.tab, r.col, r.typ);
            EXCEPTION WHEN OTHERS THEN
                RAISE NOTICE 'Statistiky sloupce %.% nelze zahodit (%)', r.tab, r.col, SQLERRM;
            END;
        END IF;
    END LOOP;
END $$;

COMMIT;
