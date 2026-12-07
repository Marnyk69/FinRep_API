-- =========================================================
-- Cascading deletes and client deletion (PostgreSQL 13). Safe to rerun.
-- =========================================================
BEGIN;

-- ---------------------------------------------------------
-- Rows that are deleted together with their parent
-- ---------------------------------------------------------

ALTER TABLE public.asset_ownership
    DROP CONSTRAINT IF EXISTS asset_ownership_client_id_fkey,
    ADD  CONSTRAINT asset_ownership_client_id_fkey
         FOREIGN KEY (client_id) REFERENCES public.clients(id) ON DELETE CASCADE,
    DROP CONSTRAINT IF EXISTS asset_ownership_asset_id_fkey,
    ADD  CONSTRAINT asset_ownership_asset_id_fkey
         FOREIGN KEY (asset_id) REFERENCES public.assets(id) ON DELETE CASCADE;

ALTER TABLE public.account_ownership
    DROP CONSTRAINT IF EXISTS account_ownership_client_id_fkey,
    ADD  CONSTRAINT account_ownership_client_id_fkey
         FOREIGN KEY (client_id) REFERENCES public.clients(id) ON DELETE CASCADE,
    DROP CONSTRAINT IF EXISTS account_ownership_account_id_fkey,
    ADD  CONSTRAINT account_ownership_account_id_fkey
         FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE public.liability_ownership
    DROP CONSTRAINT IF EXISTS liability_ownership_client_id_fkey,
    ADD  CONSTRAINT liability_ownership_client_id_fkey
         FOREIGN KEY (client_id) REFERENCES public.clients(id) ON DELETE CASCADE;

ALTER TABLE public.account_products
    DROP CONSTRAINT IF EXISTS account_products_account_id_fkey,
    ADD  CONSTRAINT account_products_account_id_fkey
         FOREIGN KEY (account_id) REFERENCES public.accounts(id) ON DELETE CASCADE;

ALTER TABLE public.account_product_flows
    DROP CONSTRAINT IF EXISTS account_product_flows_account_product_id_fkey,
    ADD  CONSTRAINT account_product_flows_account_product_id_fkey
         FOREIGN KEY (account_product_id) REFERENCES public.account_products(id) ON DELETE CASCADE;

ALTER TABLE public.account_product_valuations
    DROP CONSTRAINT IF EXISTS account_product_valuations_account_product_id_fkey,
    ADD  CONSTRAINT account_product_valuations_account_product_id_fkey
         FOREIGN KEY (account_product_id) REFERENCES public.account_products(id) ON DELETE CASCADE;

ALTER TABLE public.rpt_portfolio_products
    DROP CONSTRAINT IF EXISTS rpt_portfolio_products_client_id_fkey,
    ADD  CONSTRAINT rpt_portfolio_products_client_id_fkey
         FOREIGN KEY (client_id) REFERENCES public.clients(id) ON DELETE CASCADE,
    DROP CONSTRAINT IF EXISTS rpt_portfolio_products_account_product_id_fkey,
    ADD  CONSTRAINT rpt_portfolio_products_account_product_id_fkey
         FOREIGN KEY (account_product_id) REFERENCES public.account_products(id) ON DELETE CASCADE;

ALTER TABLE public.rpt_portfolio_summary
    DROP CONSTRAINT IF EXISTS rpt_portfolio_summary_client_id_fkey,
    ADD  CONSTRAINT rpt_portfolio_summary_client_id_fkey
         FOREIGN KEY (client_id) REFERENCES public.clients(id) ON DELETE CASCADE;

ALTER TABLE public.rpt_product_timeseries
    DROP CONSTRAINT IF EXISTS rpt_product_timeseries_client_id_fkey,
    ADD  CONSTRAINT rpt_product_timeseries_client_id_fkey
         FOREIGN KEY (client_id) REFERENCES public.clients(id) ON DELETE CASCADE,
    DROP CONSTRAINT IF EXISTS rpt_product_timeseries_account_product_id_fkey,
    ADD  CONSTRAINT rpt_product_timeseries_account_product_id_fkey
         FOREIGN KEY (account_product_id) REFERENCES public.account_products(id) ON DELETE CASCADE;

ALTER TABLE public.rpt_portfolio_timeseries
    DROP CONSTRAINT IF EXISTS rpt_portfolio_timeseries_client_id_fkey,
    ADD  CONSTRAINT rpt_portfolio_timeseries_client_id_fkey
         FOREIGN KEY (client_id) REFERENCES public.clients(id) ON DELETE CASCADE;

-- Indexes for the cascades.
DROP INDEX IF EXISTS public.rpt_portfolio_products_client_idx;
DROP INDEX IF EXISTS public.account_product_valuations_ap_idx;
CREATE INDEX IF NOT EXISTS rpt_portfolio_products_ap_idx
    ON public.rpt_portfolio_products (account_product_id);
CREATE INDEX IF NOT EXISTS rpt_product_timeseries_ap_idx
    ON public.rpt_product_timeseries (account_product_id);
CREATE INDEX IF NOT EXISTS liabilities_collateral_asset_id_idx
    ON public.liabilities (collateral_asset_id);


-- ---------------------------------------------------------
-- Delete a client with the assets, accounts and liabilities it owns alone.
-- ---------------------------------------------------------
CREATE OR REPLACE FUNCTION public.delete_client(p_client_id BIGINT)
RETURNS void
LANGUAGE plpgsql VOLATILE SECURITY INVOKER
SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'delete_client vyžaduje izolaci READ COMMITTED'
            USING ERRCODE = '25000';
    END IF;

    PERFORM c.id FROM public.clients c WHERE c.id = p_client_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Klient nenalezen' USING ERRCODE = 'P0002';
    END IF;

    PERFORM l.id FROM public.liabilities l
    WHERE EXISTS (SELECT 1 FROM public.liability_ownership o
                  WHERE o.liability_id = l.id AND o.client_id = p_client_id)
    ORDER BY l.id FOR UPDATE OF l;

    PERFORM a.id FROM public.accounts a
    WHERE EXISTS (SELECT 1 FROM public.account_ownership o
                  WHERE o.account_id = a.id AND o.client_id = p_client_id)
    ORDER BY a.id FOR UPDATE OF a;

    PERFORM s.id FROM public.assets s
    WHERE EXISTS (SELECT 1 FROM public.asset_ownership o
                  WHERE o.asset_id = s.id AND o.client_id = p_client_id)
    ORDER BY s.id FOR UPDATE OF s;

    DELETE FROM public.liabilities l
    WHERE EXISTS (SELECT 1 FROM public.liability_ownership o
                  WHERE o.liability_id = l.id AND o.client_id = p_client_id)
      AND NOT EXISTS (SELECT 1 FROM public.liability_ownership o
                      WHERE o.liability_id = l.id AND o.client_id <> p_client_id);

    DELETE FROM public.accounts a
    WHERE EXISTS (SELECT 1 FROM public.account_ownership o
                  WHERE o.account_id = a.id AND o.client_id = p_client_id)
      AND NOT EXISTS (SELECT 1 FROM public.account_ownership o
                      WHERE o.account_id = a.id AND o.client_id <> p_client_id);

    DELETE FROM public.assets s
    WHERE EXISTS (SELECT 1 FROM public.asset_ownership o
                  WHERE o.asset_id = s.id AND o.client_id = p_client_id)
      AND NOT EXISTS (SELECT 1 FROM public.asset_ownership o
                      WHERE o.asset_id = s.id AND o.client_id <> p_client_id);

    DELETE FROM public.clients WHERE id = p_client_id;
END
$$;

COMMIT;