-- Row level security (PostgreSQL 13).
-- Run as the table owner after schema.sql, auth.sql and reporting.sql.
BEGIN;

ALTER TABLE public.users ADD COLUMN IF NOT EXISTS db_role TEXT UNIQUE;

DO $$
BEGIN
    IF NOT pg_has_role(current_user, (SELECT relowner FROM pg_class
                                      WHERE oid = 'public.users'::regclass), 'USAGE')
       OR (SELECT relforcerowsecurity FROM pg_class WHERE oid = 'public.users'::regclass)
    THEN
        RAISE EXCEPTION 'Spusťte jako vlastník users; users nesmí mít FORCE RLS.';
    END IF;
END $$;

CREATE OR REPLACE FUNCTION public.current_advisor_id() RETURNS BIGINT
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT u.id
    FROM public.users u
    WHERE u.is_active AND
        CASE WHEN session_user = 'app_backend'
            THEN u.id = NULLIF(current_setting('app.user_id', true), '')::bigint
            ELSE u.db_role = session_user
        END
$$;

CREATE OR REPLACE FUNCTION public.current_service_admin() RETURNS BOOLEAN
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS (
        SELECT 1 FROM public.users u
        WHERE u.id = (SELECT public.current_advisor_id()) AND u.is_active AND u.is_admin
    )
$$;

-- Login lookup by e-mail, for app_backend only.
DROP FUNCTION IF EXISTS public.app_login_user(TEXT);
CREATE OR REPLACE FUNCTION public.app_login_user(p_email TEXT)
RETURNS TABLE (id BIGINT, is_active BOOLEAN)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF session_user <> 'app_backend' THEN
        RAISE EXCEPTION 'Login lookup is reserved for app_backend' USING ERRCODE = '42501';
    END IF;
    RETURN QUERY SELECT u.id, u.is_active
                 FROM public.users u
                 JOIN public.user_credentials c ON c.user_id = u.id
                 WHERE lower(u.email) = lower(p_email);
END $$;

ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS users_self ON public.users;
CREATE POLICY users_self ON public.users FOR SELECT
    USING (id = (SELECT public.current_advisor_id()));

-- Credentials and tokens are visible to app_backend only.
DO $$
DECLARE t TEXT;
BEGIN
    DROP POLICY IF EXISTS credentials_api_only ON public.user_credentials;
    DROP POLICY IF EXISTS sessions_api_only ON public.user_sessions;

    FOREACH t IN ARRAY ARRAY['user_credentials', 'user_sessions'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS backend_auth ON public.%I', t);
        EXECUTE format('CREATE POLICY backend_auth ON public.%I FOR ALL
                        USING (session_user = ''app_backend'')
                        WITH CHECK (session_user = ''app_backend'')', t);
    END LOOP;
END $$;

-- Revoke sessions when credentials change.
CREATE OR REPLACE FUNCTION public.auth_credentials_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.user_id IS DISTINCT FROM OLD.user_id THEN
        RAISE EXCEPTION 'Credential owner cannot be changed' USING ERRCODE = '42501';
    END IF;
    IF NEW.password_hash IS DISTINCT FROM OLD.password_hash THEN
        NEW.password_changed_at := clock_timestamp();
        NEW.failed_attempts := 0;
        NEW.locked_until := NULL;
    END IF;
    IF NEW.password_hash IS DISTINCT FROM OLD.password_hash
       OR NEW.totp_enabled_at IS DISTINCT FROM OLD.totp_enabled_at
       OR (OLD.totp_enabled_at IS NOT NULL AND
           NEW.totp_secret_encrypted IS DISTINCT FROM OLD.totp_secret_encrypted)
    THEN
        UPDATE public.user_sessions SET revoked_at = clock_timestamp()
        WHERE user_id = OLD.user_id AND revoked_at IS NULL;
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS auth_credentials_changed ON public.user_credentials;
CREATE TRIGGER auth_credentials_changed BEFORE UPDATE ON public.user_credentials
    FOR EACH ROW EXECUTE FUNCTION public.auth_credentials_changed();

-- Shared dictionaries: users read, the service admin writes.
DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'currencies', 'exchange_rates', 'account_types', 'product_classes',
        'regions', 'asset_classes', 'asset_subclasses', 'liability_types', 'flow_types'
    ] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS shared_read ON public.%I', t);
        EXECUTE format('CREATE POLICY shared_read ON public.%I FOR SELECT
                        USING ((SELECT public.current_advisor_id()) IS NOT NULL)', t);
        EXECUTE format('DROP POLICY IF EXISTS shared_admin ON public.%I', t);
        EXECUTE format('CREATE POLICY shared_admin ON public.%I FOR ALL
                        USING ((SELECT public.current_service_admin()))
                        WITH CHECK ((SELECT public.current_service_admin()))', t);
    END LOOP;
END $$;

-- Shared and private catalogues.
DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['institutions', 'buckets', 'products'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS catalog_read ON public.%I', t);
        EXECUTE format('CREATE POLICY catalog_read ON public.%I FOR SELECT
            USING ((SELECT public.current_advisor_id()) IS NOT NULL AND
                   (advisor_id IS NULL OR advisor_id = (SELECT public.current_advisor_id())))', t);
        EXECUTE format('DROP POLICY IF EXISTS catalog_write ON public.%I', t);
        EXECUTE format('CREATE POLICY catalog_write ON public.%I FOR ALL
            USING (advisor_id = (SELECT public.current_advisor_id()) OR
                   (advisor_id IS NULL AND (SELECT public.current_service_admin())))
            WITH CHECK (advisor_id = (SELECT public.current_advisor_id()) OR
                   (advisor_id IS NULL AND (SELECT public.current_service_admin())))', t);
    END LOOP;
END $$;

DROP POLICY IF EXISTS product_producer_boundary ON public.products;
CREATE POLICY product_producer_boundary ON public.products AS RESTRICTIVE FOR ALL
    USING (true)
    WITH CHECK (
        producer_id IS NULL OR EXISTS (
            SELECT 1 FROM public.institutions i WHERE i.id = products.producer_id
            AND (i.advisor_id IS NULL OR i.advisor_id = products.advisor_id)
        )
    );

-- Keep the owner of a catalogue row.
CREATE OR REPLACE FUNCTION public.keep_advisor_id() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF NEW.advisor_id IS DISTINCT FROM OLD.advisor_id
       AND NOT EXISTS (
           SELECT 1 FROM pg_class c WHERE c.oid = TG_RELID
           AND pg_has_role(current_user, c.relowner, 'USAGE')
       ) THEN
        RAISE EXCEPTION 'advisor_id cannot be changed' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;

DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'clients', 'assets', 'accounts', 'liabilities', 'institutions', 'buckets', 'products'
    ] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS keep_advisor_id ON public.%I', t);
        EXECUTE format('CREATE TRIGGER keep_advisor_id BEFORE UPDATE OF advisor_id
                        ON public.%I FOR EACH ROW EXECUTE FUNCTION public.keep_advisor_id()', t);
    END LOOP;
    FOREACH t IN ARRAY ARRAY['clients', 'assets', 'accounts', 'liabilities'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS advisor_own ON public.%I', t);
        EXECUTE format('CREATE POLICY advisor_own ON public.%I FOR ALL
                        USING (advisor_id = (SELECT public.current_advisor_id()))
                        WITH CHECK (advisor_id = (SELECT public.current_advisor_id()))', t);
    END LOOP;
END $$;

DROP POLICY IF EXISTS account_institution_boundary ON public.accounts;
CREATE POLICY account_institution_boundary ON public.accounts AS RESTRICTIVE FOR ALL
    USING (true)
    WITH CHECK (
        institution_id IS NULL OR EXISTS (
            SELECT 1 FROM public.institutions i WHERE i.id = accounts.institution_id
            AND (i.advisor_id IS NULL OR i.advisor_id = accounts.advisor_id)
        )
    );

DROP POLICY IF EXISTS liability_reference_boundary ON public.liabilities;
CREATE POLICY liability_reference_boundary ON public.liabilities AS RESTRICTIVE FOR ALL
    USING (true)
    WITH CHECK (
        (institution_id IS NULL OR EXISTS (
            SELECT 1 FROM public.institutions i WHERE i.id = liabilities.institution_id
            AND (i.advisor_id IS NULL OR i.advisor_id = liabilities.advisor_id)
        ))
        AND (collateral_asset_id IS NULL OR EXISTS (
            SELECT 1 FROM public.assets a WHERE a.id = liabilities.collateral_asset_id
            AND a.advisor_id = liabilities.advisor_id
        ))
    );

ALTER TABLE public.account_products ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS account_products_own ON public.account_products;
CREATE POLICY account_products_own ON public.account_products FOR ALL
    USING (EXISTS (
        SELECT 1 FROM public.accounts a WHERE a.id = account_products.account_id
        AND a.advisor_id = (SELECT public.current_advisor_id())
    ))
    WITH CHECK (
        EXISTS (SELECT 1 FROM public.accounts a WHERE a.id = account_products.account_id
                AND a.advisor_id = (SELECT public.current_advisor_id()))
        AND EXISTS (SELECT 1 FROM public.products p WHERE p.id = account_products.product_id
                    AND (p.advisor_id IS NULL OR p.advisor_id = (SELECT public.current_advisor_id())))
        AND (bucket_id IS NULL OR EXISTS (
            SELECT 1 FROM public.buckets b WHERE b.id = account_products.bucket_id
            AND (b.advisor_id IS NULL OR b.advisor_id = (SELECT public.current_advisor_id()))
        ))
    );

-- Child rows through their parent.
DO $$
DECLARE t TEXT; parent TEXT; fk TEXT; condition TEXT;
BEGIN
    FOR t, parent, fk IN SELECT * FROM (VALUES
        ('account_product_flows', 'account_products', 'account_product_id'),
        ('account_product_valuations', 'account_products', 'account_product_id'),
        ('liability_balances', 'liabilities', 'liability_id'),
        ('asset_valuations', 'assets', 'asset_id')
    ) AS pairs(tab, par, key) LOOP
        condition := format('EXISTS (SELECT 1 FROM public.%I p WHERE p.id = %I.%I)', parent, t, fk);
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS parent_own ON public.%I', t);
        EXECUTE format('CREATE POLICY parent_own ON public.%I FOR ALL USING (%s)
                        WITH CHECK (%s)', t, condition, condition);
    END LOOP;

    FOR t, parent, fk IN SELECT * FROM (VALUES
        ('account_ownership', 'accounts', 'account_id'),
        ('asset_ownership', 'assets', 'asset_id'),
        ('liability_ownership', 'liabilities', 'liability_id')
    ) AS pairs(tab, par, key) LOOP
        condition := format(
            'EXISTS (SELECT 1 FROM public.%I p JOIN public.clients c
                     ON c.advisor_id = p.advisor_id
                     WHERE p.id = %I.%I AND c.id = %I.client_id
                     AND p.advisor_id = (SELECT public.current_advisor_id()))', parent, t, fk, t);
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS ownership_own ON public.%I', t);
        EXECUTE format('CREATE POLICY ownership_own ON public.%I FOR ALL USING (%s)
                        WITH CHECK (%s)', t, condition, condition);
    END LOOP;
END $$;

-- Product weights.
DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'product_region_weights', 'product_currency_weights'
    ] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS weights_read ON public.%I', t);
        EXECUTE format('CREATE POLICY weights_read ON public.%I FOR SELECT
            USING (EXISTS (SELECT 1 FROM public.products p WHERE p.id = %I.product_id))', t, t);
        EXECUTE format('DROP POLICY IF EXISTS weights_write ON public.%I', t);
        EXECUTE format('CREATE POLICY weights_write ON public.%I FOR ALL
            USING (EXISTS (SELECT 1 FROM public.products p WHERE p.id = %I.product_id AND
                (p.advisor_id = (SELECT public.current_advisor_id()) OR
                 (p.advisor_id IS NULL AND (SELECT public.current_service_admin())))))
            WITH CHECK (EXISTS (SELECT 1 FROM public.products p WHERE p.id = %I.product_id AND
                (p.advisor_id = (SELECT public.current_advisor_id()) OR
                 (p.advisor_id IS NULL AND (SELECT public.current_service_admin())))))', t, t, t);
    END LOOP;
END $$;

-- Holding metrics and issues: the API reads only.
ALTER TABLE public.account_product_metrics ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS metrics_own ON public.account_product_metrics;
CREATE POLICY metrics_own ON public.account_product_metrics FOR SELECT
    USING (advisor_id = (SELECT public.current_advisor_id()));

ALTER TABLE public.account_product_issues ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS issues_own ON public.account_product_issues;
CREATE POLICY issues_own ON public.account_product_issues FOR SELECT
    USING (advisor_id = (SELECT public.current_advisor_id()));

-- BI outputs: rows of own clients, read only.
ALTER TABLE public.rpt_portfolio_products ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS rpt_portfolio_products_own ON public.rpt_portfolio_products;
CREATE POLICY rpt_portfolio_products_own ON public.rpt_portfolio_products FOR SELECT
    USING (advisor_id = (SELECT public.current_advisor_id()));

ALTER TABLE public.rpt_portfolio_summary ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS rpt_portfolio_summary_own ON public.rpt_portfolio_summary;
CREATE POLICY rpt_portfolio_summary_own ON public.rpt_portfolio_summary FOR SELECT
    USING (advisor_id = (SELECT public.current_advisor_id()));

ALTER TABLE public.rpt_product_timeseries ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS rpt_product_timeseries_own ON public.rpt_product_timeseries;
CREATE POLICY rpt_product_timeseries_own ON public.rpt_product_timeseries FOR SELECT
    USING (advisor_id = (SELECT public.current_advisor_id()));

ALTER TABLE public.rpt_portfolio_timeseries ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS rpt_portfolio_timeseries_own ON public.rpt_portfolio_timeseries;
CREATE POLICY rpt_portfolio_timeseries_own ON public.rpt_portfolio_timeseries FOR SELECT
    USING (advisor_id = (SELECT public.current_advisor_id()));

ALTER TABLE public.rpt_client_allocation ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS rpt_client_allocation_own ON public.rpt_client_allocation;
CREATE POLICY rpt_client_allocation_own ON public.rpt_client_allocation FOR SELECT
    USING (advisor_id = (SELECT public.current_advisor_id()));

DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'rpt_calc_issues', 'rpt_client_assets', 'rpt_client_liabilities', 'rpt_client_net_worth'
    ] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS %I ON public.%I', t || '_own', t);
        EXECUTE format('CREATE POLICY %I ON public.%I FOR SELECT
                        USING (advisor_id = (SELECT public.current_advisor_id()))', t || '_own', t);
    END LOOP;
END $$;

COMMIT;
