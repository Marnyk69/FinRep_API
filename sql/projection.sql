-- =========================================================
-- Product subclasses and the portfolio outlook (PostgreSQL 13).
-- Run as the table owner after security.sql and before calc.sql.
-- =========================================================
BEGIN;

-- ---------------------------------------------------------
-- Index series
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.index_series (
    code          TEXT    PRIMARY KEY,
    name          TEXT    NOT NULL,
    currency_code CHAR(3) NOT NULL,
    source        TEXT    NOT NULL,
    licence       TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS public.index_returns (
    series    TEXT    NOT NULL REFERENCES public.index_series(code),
    month     DATE    NOT NULL CHECK (EXTRACT(DAY FROM month) = 1),
    return    NUMERIC NOT NULL CHECK (return > -1),
    loaded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (series, month)
);

INSERT INTO public.index_series (code, name, currency_code, source, licence) VALUES
    ('french_north_america', 'Akcie Severní Amerika', 'USD',
     'Kenneth R. French Data Library, North_America_3_Factors: výnos = Mkt-RF + RF',
     'Copyright E. F. Fama a K. R. French, licence neuvedena; pro komerční nasazení vyžádat souhlas'),
    ('french_europe', 'Akcie Evropa', 'USD',
     'Kenneth R. French Data Library, Europe_3_Factors: výnos = Mkt-RF + RF',
     'Copyright E. F. Fama a K. R. French, licence neuvedena; pro komerční nasazení vyžádat souhlas'),
    ('french_japan', 'Akcie Japonsko', 'USD',
     'Kenneth R. French Data Library, Japan_3_Factors: výnos = Mkt-RF + RF',
     'Copyright E. F. Fama a K. R. French, licence neuvedena; pro komerční nasazení vyžádat souhlas'),
    ('french_asia_pacific_ex_japan', 'Akcie Pacifik bez Japonska (vyspělé trhy)', 'USD',
     'Kenneth R. French Data Library, Asia_Pacific_ex_Japan_3_Factors: výnos = Mkt-RF + RF',
     'Copyright E. F. Fama a K. R. French, licence neuvedena; pro komerční nasazení vyžádat souhlas'),
    ('french_emerging', 'Akcie rozvíjejících se trhů', 'USD',
     'Kenneth R. French Data Library, Emerging_5_Factors: výnos = Mkt-RF + RF',
     'Copyright E. F. Fama a K. R. French, licence neuvedena; pro komerční nasazení vyžádat souhlas'),
    ('eurostat_cz_10y', 'Státní dluhopisy CZK (10 let)', 'CZK',
     'Eurostat irt_lt_mcby_m, CZ (data ČNB): měsíční průměr výnosu do splatnosti, výnos podle Swinkels (2019)',
     'Eurostat: opakované užití povoleno s uvedením zdroje'),
    ('eurostat_ea_10y', 'Státní dluhopisy EUR (10 let, eurozóna)', 'EUR',
     'Eurostat irt_lt_mcby_m, EA: měsíční průměr výnosu do splatnosti, výnos podle Swinkels (2019)',
     'Eurostat: opakované užití povoleno s uvedením zdroje'),
    ('fred_dgs10', 'Státní dluhopisy USD (10 let)', 'USD',
     'FRED DGS10 (Federal Reserve Board, H.15): výnos do splatnosti ke konci měsíce, výnos podle Swinkels (2019)',
     'Public domain, citace: FRED, Federal Reserve Bank of St. Louis'),
    ('cnb_repo', 'Peněžní trh CZK (2T repo sazba ČNB)', 'CZK',
     'ČNB, vývoj 2T repo sazby: průměrná sazba měsíce, měsíční výnos = (1 + sazba)^(1/12) - 1',
     'Podmínky webu ČNB: ukládání a šíření povoleno, Zdroj: ČNB'),
    ('worldbank_gold', 'Zlato', 'USD',
     'World Bank Pink Sheet (CMO Historical Data Monthly), Gold: měsíční průměr ceny',
     'CC BY 4.0, Zdroj: World Bank'),
    ('worldbank_silver', 'Stříbro', 'USD',
     'World Bank Pink Sheet (CMO Historical Data Monthly), Silver: měsíční průměr ceny',
     'CC BY 4.0, Zdroj: World Bank')
ON CONFLICT (code) DO UPDATE
    SET name = EXCLUDED.name, currency_code = EXCLUDED.currency_code,
        source = EXCLUDED.source, licence = EXCLUDED.licence;


-- ---------------------------------------------------------
-- Product subclasses and subclass weights
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.product_subclasses (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_class_id BIGINT NOT NULL REFERENCES public.product_classes(id),
    code             TEXT   NOT NULL UNIQUE,
    name             TEXT   NOT NULL,
    index_series     TEXT   REFERENCES public.index_series(code),
    sort_order       INT,
    created_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (product_class_id, name)
);

CREATE TABLE IF NOT EXISTS public.product_subclass_weights (
    product_id          BIGINT  NOT NULL REFERENCES public.products(id) ON DELETE CASCADE,
    product_subclass_id BIGINT  NOT NULL REFERENCES public.product_subclasses(id),
    as_of_date          DATE    NOT NULL,
    weight              NUMERIC NOT NULL CHECK (weight >= 0 AND weight <= 1),
    created_at          timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (product_id, product_subclass_id, as_of_date)
);

-- Default classes and subclasses.
INSERT INTO public.product_classes (code, name, sort_order) VALUES
    ('equity', 'Akcie', 1), ('bonds', 'Dluhopisy', 2), ('cash', 'Peněžní trh', 3),
    ('real_estate', 'Nemovitosti', 4), ('commodities', 'Komodity', 5),
    ('crypto', 'Kryptoměny', 6), ('other', 'Ostatní', 7)
ON CONFLICT (code) DO NOTHING;

INSERT INTO public.product_subclasses (product_class_id, code, name, index_series, sort_order)
SELECT k.id, s.code, s.name, s.series, s.sort_order
FROM (VALUES
    ('equity', 'equity_north_america', 'Severní Amerika', 'french_north_america', 1),
    ('equity', 'equity_europe', 'Evropa', 'french_europe', 2),
    ('equity', 'equity_japan', 'Japonsko', 'french_japan', 3),
    ('equity', 'equity_pacific_ex_japan', 'Pacifik bez Japonska (vyspělé trhy)', 'french_asia_pacific_ex_japan', 4),
    ('equity', 'equity_emerging', 'Rozvíjející se trhy', 'french_emerging', 5),
    ('equity', 'equity_sector', 'Sektorové a tematické', NULL, 6),
    ('equity', 'equity_single', 'Jednotlivé tituly', NULL, 7),
    ('bonds', 'bonds_gov_czk', 'Státní CZK', 'eurostat_cz_10y', 1),
    ('bonds', 'bonds_gov_usd', 'Státní USD', 'fred_dgs10', 2),
    ('bonds', 'bonds_gov_eur', 'Státní EUR', 'eurostat_ea_10y', 3),
    ('bonds', 'bonds_short_czk', 'Krátkodobé a velmi krátkodobé CZK', NULL, 4),
    ('bonds', 'bonds_corporate', 'Korporátní (investiční stupeň)', NULL, 5),
    ('bonds', 'bonds_high_yield', 'Vysoký výnos', NULL, 6),
    ('bonds', 'bonds_other', 'Ostatní dluhopisy', NULL, 7),
    ('cash', 'cash_czk', 'CZK', 'cnb_repo', 1),
    ('cash', 'cash_other', 'Ostatní měny', NULL, 2),
    ('real_estate', 'real_estate_listed', 'Nemovitostní akcie a REIT', NULL, 1),
    ('real_estate', 'real_estate_direct', 'Přímé nemovitostní fondy', NULL, 2),
    ('commodities', 'commodities_gold', 'Zlato', 'worldbank_gold', 1),
    ('commodities', 'commodities_silver', 'Stříbro', 'worldbank_silver', 2),
    ('commodities', 'commodities_precious_other', 'Ostatní drahé kovy', NULL, 3),
    ('commodities', 'commodities_broad', 'Široký koš', NULL, 4),
    ('commodities', 'commodities_energy', 'Energie', NULL, 5),
    ('crypto', 'crypto_bitcoin', 'Bitcoin', NULL, 1),
    ('crypto', 'crypto_other', 'Ostatní kryptoměny', NULL, 2),
    ('other', 'other_structured', 'Strukturované, zajištěné a garantované', NULL, 1),
    ('other', 'other_alternative', 'Alternativní strategie', NULL, 2)
) AS s (class_code, code, name, series, sort_order)
JOIN public.product_classes k ON k.code = s.class_code
ON CONFLICT DO NOTHING;

INSERT INTO public.product_subclasses (product_class_id, code, name, sort_order)
SELECT id, code || '_unclassified', 'Nezařazeno', 99
FROM public.product_classes
ON CONFLICT DO NOTHING;


-- ---------------------------------------------------------
-- Upgrade from earlier versions
-- ---------------------------------------------------------
DO $$
BEGIN
    IF to_regclass('public.product_class_weights') IS NOT NULL THEN
        INSERT INTO public.product_subclass_weights (product_id, product_subclass_id, as_of_date, weight, created_at)
        SELECT w.product_id, s.id, w.as_of_date, w.weight, w.created_at
        FROM public.product_class_weights w
        JOIN public.product_classes k ON k.id = w.product_class_id
        JOIN public.product_subclasses s ON s.code = k.code || '_unclassified'
        ON CONFLICT DO NOTHING;
        DROP TABLE public.product_class_weights;
    END IF;

    DROP TABLE IF EXISTS public.product_class_returns;
    DROP TABLE IF EXISTS public.client_target_allocations;
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = 'public' AND table_name = 'client_sim_allocations'
                 AND column_name = 'product_class_id') THEN
        DROP TABLE public.client_sim_allocations;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = 'public' AND table_name = 'rpt_client_projection_info'
                 AND column_name = 'unclassified_share') THEN
        DROP TABLE public.rpt_client_projection_info;
        DROP TABLE IF EXISTS public.rpt_client_projection;
    END IF;
END $$;


-- ---------------------------------------------------------
-- Proposed split and simulation outputs
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.client_sim_allocations (
    client_id           BIGINT  NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    product_subclass_id BIGINT  NOT NULL REFERENCES public.product_subclasses(id),
    advisor_id          BIGINT  NOT NULL REFERENCES public.users(id),
    weight              NUMERIC NOT NULL CHECK (weight > 0 AND weight <= 1),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, product_subclass_id)
);
CREATE INDEX IF NOT EXISTS client_sim_allocations_advisor_idx
    ON public.client_sim_allocations (advisor_id);

CREATE TABLE IF NOT EXISTS public.rpt_client_projection (
    advisor_id   BIGINT  NOT NULL,
    client_id    BIGINT  NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    scenario     TEXT    NOT NULL CHECK (scenario IN ('current', 'target')),
    month_index  INT     NOT NULL CHECK (month_index >= 0),
    value_date   DATE    NOT NULL,
    p10          NUMERIC NOT NULL,
    p50          NUMERIC NOT NULL,
    p90          NUMERIC NOT NULL,
    refreshed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, scenario, month_index)
);
CREATE INDEX IF NOT EXISTS rpt_client_projection_advisor_idx
    ON public.rpt_client_projection (advisor_id);

CREATE TABLE IF NOT EXISTS public.rpt_client_projection_info (
    advisor_id      BIGINT  NOT NULL,
    client_id       BIGINT  PRIMARY KEY REFERENCES public.clients(id) ON DELETE CASCADE,
    currency_code   CHAR(3) NOT NULL,
    as_of_date      DATE    NOT NULL,
    portfolio_value NUMERIC NOT NULL,
    start_value     NUMERIC NOT NULL,
    covered_share   NUMERIC NOT NULL,
    excluded        JSONB   NOT NULL,
    horizon_months  INT     NOT NULL,
    simulations     INT     NOT NULL,
    seed            BIGINT  NOT NULL,
    returns_from    DATE    NOT NULL,
    returns_to      DATE    NOT NULL,
    fee_current     NUMERIC,
    fee_target      NUMERIC,
    has_target      BOOLEAN NOT NULL,
    missing_ter     JSONB   NOT NULL DEFAULT '[]',
    calculated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS rpt_client_projection_info_advisor_idx
    ON public.rpt_client_projection_info (advisor_id);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema = 'public' AND table_name = 'rpt_client_projection_info'
                     AND column_name = 'missing_ter') THEN
        DELETE FROM public.rpt_client_projection;
        DELETE FROM public.rpt_client_projection_info;
        ALTER TABLE public.rpt_client_projection_info
            ADD COLUMN missing_ter JSONB NOT NULL DEFAULT '[]';
    END IF;
END $$;

ALTER TABLE public.rpt_client_projection      ADD COLUMN IF NOT EXISTS client_name TEXT;
ALTER TABLE public.rpt_client_projection_info ADD COLUMN IF NOT EXISTS client_name TEXT;


-- ---------------------------------------------------------
-- Row level security
-- ---------------------------------------------------------
ALTER TABLE public.index_series               ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.index_returns              ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.product_subclasses         ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.product_subclass_weights   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.client_sim_allocations     ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.rpt_client_projection      ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.rpt_client_projection_info ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS shared_read ON public.index_series;
CREATE POLICY shared_read ON public.index_series FOR SELECT
    USING ((SELECT public.current_advisor_id()) IS NOT NULL);
DROP POLICY IF EXISTS shared_read ON public.index_returns;
CREATE POLICY shared_read ON public.index_returns FOR SELECT
    USING ((SELECT public.current_advisor_id()) IS NOT NULL);

DROP POLICY IF EXISTS shared_read ON public.product_subclasses;
CREATE POLICY shared_read ON public.product_subclasses FOR SELECT
    USING ((SELECT public.current_advisor_id()) IS NOT NULL);
DROP POLICY IF EXISTS shared_admin ON public.product_subclasses;
CREATE POLICY shared_admin ON public.product_subclasses FOR ALL
    USING ((SELECT public.current_service_admin()))
    WITH CHECK ((SELECT public.current_service_admin()));

DROP POLICY IF EXISTS weights_read ON public.product_subclass_weights;
CREATE POLICY weights_read ON public.product_subclass_weights FOR SELECT
    USING (EXISTS (SELECT 1 FROM public.products p WHERE p.id = product_subclass_weights.product_id));
DROP POLICY IF EXISTS weights_write ON public.product_subclass_weights;
CREATE POLICY weights_write ON public.product_subclass_weights FOR ALL
    USING (EXISTS (SELECT 1 FROM public.products p WHERE p.id = product_subclass_weights.product_id AND
        (p.advisor_id = (SELECT public.current_advisor_id()) OR
         (p.advisor_id IS NULL AND (SELECT public.current_service_admin())))))
    WITH CHECK (EXISTS (SELECT 1 FROM public.products p WHERE p.id = product_subclass_weights.product_id AND
        (p.advisor_id = (SELECT public.current_advisor_id()) OR
         (p.advisor_id IS NULL AND (SELECT public.current_service_admin())))));

DROP POLICY IF EXISTS sim_allocation_own ON public.client_sim_allocations;
CREATE POLICY sim_allocation_own ON public.client_sim_allocations FOR ALL
    USING (advisor_id = (SELECT public.current_advisor_id()))
    WITH CHECK (advisor_id = (SELECT public.current_advisor_id()) AND EXISTS (
        SELECT 1 FROM public.clients c
        WHERE c.id = client_sim_allocations.client_id
          AND c.advisor_id = client_sim_allocations.advisor_id));

DROP TRIGGER IF EXISTS keep_advisor_id ON public.client_sim_allocations;
CREATE TRIGGER keep_advisor_id BEFORE UPDATE OF advisor_id
    ON public.client_sim_allocations FOR EACH ROW EXECUTE FUNCTION public.keep_advisor_id();

DROP POLICY IF EXISTS rpt_client_projection_own ON public.rpt_client_projection;
CREATE POLICY rpt_client_projection_own ON public.rpt_client_projection FOR SELECT
    USING (advisor_id = (SELECT public.current_advisor_id()));
DROP POLICY IF EXISTS rpt_client_projection_info_own ON public.rpt_client_projection_info;
CREATE POLICY rpt_client_projection_info_own ON public.rpt_client_projection_info FOR SELECT
    USING (advisor_id = (SELECT public.current_advisor_id()));

COMMIT;
