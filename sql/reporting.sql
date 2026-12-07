-- =========================================================
-- Tabulky metrik a výstupů pro BI (PostgreSQL 13)
-- Skript lze spouštět opakovaně: doplní chybějící tabulky a sloupce.
-- Politiky RLS jsou v security.sql, kaskády v cascade.sql.
-- =========================================================
BEGIN;

ALTER TABLE account_products
    ADD COLUMN IF NOT EXISTS is_in_portfolio BOOLEAN NOT NULL DEFAULT TRUE;

-- Směr druhu toku pro výpočet (viz schema.sql). Starší databáze: druhy, se
-- kterými výpočet počítal podle kódu, dostanou svůj směr, ostatní 'none'
-- (výpočet je ignoroval i dřív); ty se vypíšou, ať je správce zkontroluje.
-- Druh toku se směrem final_withdrawal se přidává ve sdíleném číselníku.
DO $$
DECLARE l_none TEXT;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema = 'public' AND table_name = 'flow_types'
                     AND column_name = 'direction') THEN
        ALTER TABLE flow_types ADD COLUMN direction TEXT;
        UPDATE flow_types
        SET direction = CASE WHEN code IN ('deposit', 'withdrawal') THEN code
                             WHEN code IN ('coupon', 'dividend') THEN 'income'
                             ELSE 'none' END;
        ALTER TABLE flow_types ALTER COLUMN direction SET NOT NULL,
            ADD CONSTRAINT flow_types_direction_check
                CHECK (direction IN ('deposit', 'withdrawal', 'final_withdrawal', 'income', 'none'));
        SELECT string_agg(code, ', ' ORDER BY code) INTO l_none
        FROM flow_types WHERE direction = 'none';
        IF l_none IS NOT NULL THEN
            RAISE WARNING 'Druhy toků mimo výpočet (direction = none), zkontrolujte: %', l_none;
        END IF;
    END IF;
END $$;
ALTER TABLE flow_types                         -- seznam směrů platí i pro dřív doplněný sloupec
    DROP CONSTRAINT IF EXISTS flow_types_direction_check,
    ADD CONSTRAINT flow_types_direction_check
        CHECK (direction IN ('deposit', 'withdrawal', 'final_withdrawal', 'income', 'none'));


-- ---------------------------------------------------------
-- Metriky výnosnosti produktu na účtu
-- Jeden řádek = celá držba (100 %) k datu as_of_date v měně currency_code.
-- Plní procedura refresh_metrics() z calc.sql.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS account_product_metrics (
    account_product_id BIGINT  NOT NULL REFERENCES account_products(id) ON DELETE CASCADE,
    advisor_id         BIGINT  NOT NULL REFERENCES users(id),
    as_of_date         DATE    NOT NULL,                -- k jakému datu se počítalo
    currency_code      CHAR(3) NOT NULL REFERENCES currencies(code),   -- měna výpočtu

    start_date         DATE,                            -- začátek sledování
    end_value_date     DATE,                            -- datum koncové hodnoty (poslední ocenění / ukončení)
    initial_value      NUMERIC NOT NULL DEFAULT 0,      -- hodnota na začátku sledování
    deposits           NUMERIC NOT NULL DEFAULT 0,
    withdrawals        NUMERIC NOT NULL DEFAULT 0,
    income             NUMERIC NOT NULL DEFAULT 0,      -- kupóny, dividendy
    end_value          NUMERIC NOT NULL DEFAULT 0,

    net_deposits       NUMERIC GENERATED ALWAYS AS
                           (deposits - withdrawals) STORED,
    total_gain         NUMERIC GENERATED ALWAYS AS
                           (end_value + withdrawals + income - deposits - initial_value) STORED,
    money_multiple     NUMERIC GENERATED ALWAYS AS
                           ((end_value + withdrawals + income)
                            / NULLIF(initial_value + deposits, 0)) STORED,
    holding_years      NUMERIC GENERATED ALWAYS AS
                           ((end_value_date - start_date) / 365.25) STORED,

    xirr               NUMERIC,                         -- 0.0612 = 6,12 % p.a.
    twr                NUMERIC,                         -- kumulativní
    twr_annualized     NUMERIC,                         -- jen pro období >= 1 rok

    calculated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_product_id, currency_code, as_of_date)
);

CREATE INDEX IF NOT EXISTS account_product_metrics_advisor_idx
    ON account_product_metrics (advisor_id, as_of_date);


-- ---------------------------------------------------------
-- Výstup pro BI: produkty v portfoliích klientů
-- Poslední spočítané metriky, částky přepočtené podílem klienta.
-- Plní procedura refresh_reports() z calc.sql.
-- (Ve verzi 13 view obchází RLS, proto tabulka.)
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS rpt_portfolio_products (
    advisor_id         BIGINT  NOT NULL,
    client_id          BIGINT  NOT NULL,
    client_name        TEXT,
    account_id         BIGINT  NOT NULL,
    account_name       TEXT,
    bucket_name        TEXT,
    account_product_id BIGINT  NOT NULL,
    product_id         BIGINT  NOT NULL,
    product_title      TEXT,
    isin               CHAR(12),
    currency_code      CHAR(3) NOT NULL,
    as_of_date         DATE    NOT NULL,
    start_date         DATE,
    end_value_date     DATE,
    holding_years      NUMERIC,
    ownership_share    NUMERIC,

    initial_value      NUMERIC,
    deposits           NUMERIC,
    withdrawals        NUMERIC,
    net_deposits       NUMERIC,
    income             NUMERIC,
    end_value          NUMERIC,
    total_gain         NUMERIC,
    portfolio_weight   NUMERIC,

    money_multiple     NUMERIC,
    xirr               NUMERIC,
    twr                NUMERIC,
    twr_annualized     NUMERIC,

    refreshed_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, account_product_id, currency_code)
);

CREATE INDEX IF NOT EXISTS rpt_portfolio_products_advisor_idx
    ON rpt_portfolio_products (advisor_id);


-- ---------------------------------------------------------
-- Výstup pro BI: souhrn portfolia klienta
-- Jeden řádek = klient v měně výpočtu. Plní refresh_reports() z calc.sql.
-- Částky za celé období jsou součty rpt_portfolio_products.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS rpt_portfolio_summary (
    advisor_id            BIGINT  NOT NULL,
    client_id             BIGINT  NOT NULL,
    client_name           TEXT,
    currency_code         CHAR(3) NOT NULL,
    as_of_date            DATE    NOT NULL,     -- k jakému datu se počítaly metriky
    start_date            DATE,                 -- začátek sledování (nejstarší držba)
    end_value_date        DATE,                 -- datum koncové hodnoty = konec všech období
    oldest_end_value_date DATE,                 -- nejstarší koncová hodnota neukončené držby (aktuálnost dat)
    holding_years         NUMERIC,
    account_count         INT,
    product_count         INT,                  -- držby v portfoliu včetně ukončených
    active_product_count  INT,                  -- neukončené držby

    initial_value         NUMERIC,
    deposits              NUMERIC,
    withdrawals           NUMERIC,
    net_deposits          NUMERIC,
    income                NUMERIC,
    end_value             NUMERIC,
    total_gain            NUMERIC,
    money_multiple        NUMERIC,
    xirr                  NUMERIC,
    twr                   NUMERIC,
    twr_annualized        NUMERIC,

    refreshed_at          timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, currency_code)      -- zároveň index pro kaskádu z clients
);

CREATE INDEX IF NOT EXISTS rpt_portfolio_summary_advisor_idx
    ON rpt_portfolio_summary (advisor_id);


-- ---------------------------------------------------------
-- Výstupy pro BI: časové řady pro grafy (plní refresh_reports() z calc.sql)
-- Řádek = den ocenění produktu (u portfolia kteréhokoli jeho produktu).
-- Částky podílem klienta, toky kumulativně od začátku sledování.
-- Jméno klienta, účet a název produktu: sekce Jména pro BI níže.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS rpt_product_timeseries (
    advisor_id         BIGINT  NOT NULL,
    client_id          BIGINT  NOT NULL,
    account_product_id BIGINT  NOT NULL,
    currency_code      CHAR(3) NOT NULL,
    value_date         DATE    NOT NULL,
    value              NUMERIC,              -- hodnota na konci dne
    initial_value      NUMERIC,              -- počáteční hodnota
    cum_deposits       NUMERIC,              -- vklady od začátku sledování
    cum_withdrawals    NUMERIC,
    cum_income         NUMERIC,              -- kupóny, dividendy
    net_invested       NUMERIC,              -- initial_value + cum_deposits - cum_withdrawals
    gain               NUMERIC,              -- value + cum_withdrawals + cum_income - initial_value - cum_deposits
    twr                NUMERIC,              -- kumulativní TWR od začátku sledování
    drawdown           NUMERIC,              -- pokles TWR od dosavadního maxima (0 = na maximu)
    refreshed_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, account_product_id, currency_code, value_date)
);

CREATE INDEX IF NOT EXISTS rpt_product_timeseries_advisor_idx
    ON rpt_product_timeseries (advisor_id);

CREATE TABLE IF NOT EXISTS rpt_portfolio_timeseries (
    advisor_id         BIGINT  NOT NULL,
    client_id          BIGINT  NOT NULL,
    currency_code      CHAR(3) NOT NULL,
    value_date         DATE    NOT NULL,
    value              NUMERIC,              -- hodnota portfolia na konci dne
    initial_value      NUMERIC,              -- součet počátečních hodnot produktů zahájených do data
    cum_deposits       NUMERIC,
    cum_withdrawals    NUMERIC,
    cum_income         NUMERIC,
    net_invested       NUMERIC,
    gain               NUMERIC,
    twr                NUMERIC,              -- poslední řádek = twr v rpt_portfolio_summary
    drawdown           NUMERIC,
    refreshed_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, currency_code, value_date)
);

CREATE INDEX IF NOT EXISTS rpt_portfolio_timeseries_advisor_idx
    ON rpt_portfolio_timeseries (advisor_id);


-- ---------------------------------------------------------
-- Výstup pro BI: alokace portfolia klienta podle regionů, měn, tříd a podtříd
-- a výnosnost každé položky. Plní refresh_reports() z calc.sql z řádků
-- rpt_portfolio_products (CZK).
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS rpt_client_allocation (
    advisor_id   BIGINT  NOT NULL,
    client_id    BIGINT  NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    dimension    TEXT    NOT NULL CHECK (dimension IN ('region', 'currency', 'class', 'subclass')),
    item_code    TEXT    NOT NULL,      -- 'europe', 'USD', 'equity', 'equity_europe', 'unclassified'
    item_name    TEXT    NOT NULL,
    sort_order   INT,
    value_czk    NUMERIC NOT NULL,
    weight       NUMERIC NOT NULL,      -- podíl v rámci klienta a dimenze
    as_of_date   DATE    NOT NULL,
    refreshed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, dimension, item_code)   -- zároveň index pro kaskádu z clients
);

CREATE INDEX IF NOT EXISTS rpt_client_allocation_advisor_idx
    ON rpt_client_allocation (advisor_id);

-- Starší databáze: dimenze 'subclass' přibyla s podtřídami produktů.
ALTER TABLE rpt_client_allocation DROP CONSTRAINT IF EXISTS rpt_client_allocation_dimension_check;
ALTER TABLE rpt_client_allocation ADD CONSTRAINT rpt_client_allocation_dimension_check
    CHECK (dimension IN ('region', 'currency', 'class', 'subclass'));

-- Výnosnost každé položky alokace, stejné sloupce jako souhrn portfolia
-- (období 1, 3 a 5 let doplní smyčka níže). Položka se počítá jako malé
-- portfolio z podílů držeb, viz refresh_reports v calc.sql.
ALTER TABLE rpt_client_allocation
    ADD COLUMN IF NOT EXISTS parent_code    TEXT,      -- u podtřídy kód její třídy
    ADD COLUMN IF NOT EXISTS start_date     DATE,
    ADD COLUMN IF NOT EXISTS initial_value  NUMERIC,
    ADD COLUMN IF NOT EXISTS deposits       NUMERIC,
    ADD COLUMN IF NOT EXISTS withdrawals    NUMERIC,
    ADD COLUMN IF NOT EXISTS net_deposits   NUMERIC,
    ADD COLUMN IF NOT EXISTS income         NUMERIC,
    ADD COLUMN IF NOT EXISTS total_gain     NUMERIC,
    ADD COLUMN IF NOT EXISTS money_multiple NUMERIC,
    ADD COLUMN IF NOT EXISTS xirr           NUMERIC,
    ADD COLUMN IF NOT EXISTS twr            NUMERIC,
    ADD COLUMN IF NOT EXISTS twr_annualized NUMERIC;


-- ---------------------------------------------------------
-- Metriky za poslední 1, 3 a 5 let ve všech čtyřech tabulkách
-- (význam viz typ return_metrics v calc.sql; částky v rpt_* podílem klienta)
--   initial_value_Ny     hodnota na začátku období
--   net_deposits_Ny      vklady - výběry (+ držby převzaté během období)
--   income_Ny            kupóny, dividendy
--   gain_Ny              zisk za období
--   twr_Ny               kumulativní TWR
--   twr_Ny_annualized    TWR p.a. (jen 3 a 5 let)
--   xirr_Ny              XIRR p.a.
-- ---------------------------------------------------------
DO $$
DECLARE t TEXT; p TEXT; c TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['account_product_metrics', 'rpt_portfolio_products',
                             'rpt_portfolio_summary', 'rpt_client_allocation'] LOOP
        EXECUTE format('ALTER TABLE public.%I ADD COLUMN IF NOT EXISTS twr_gap TEXT', t);
        FOREACH p IN ARRAY ARRAY['1y', '3y', '5y'] LOOP
            FOREACH c IN ARRAY ARRAY['initial_value_' || p, 'net_deposits_' || p, 'income_' || p,
                                     'gain_' || p, 'twr_' || p, 'twr_' || p || '_annualized',
                                     'xirr_' || p] LOOP
                CONTINUE WHEN c = 'twr_1y_annualized';
                EXECUTE format('ALTER TABLE public.%I ADD COLUMN IF NOT EXISTS %I NUMERIC', t, c);
            END LOOP;
        END LOOP;
    END LOOP;
END $$;


-- ---------------------------------------------------------
-- Problémy držeb při výpočtu
-- Bez tohoto seznamu by držba, kterou nejde spočítat, z reportu zmizela
-- beze stopy, a výsledek spočítaný s výhradou by se nedal poznat.
-- Chyba (severity 'error'): držba nemá metriky k datu přepočtu.
--   no_data                držba nemá žádný tok ani ocenění
--   no_valuation           otevřená držba má toky, ale žádné ocenění
--   missing_rate           chybí kurz pro ocenění nebo tok, který výpočet použije
--   missing_withdrawal     ukončená držba bez závěrečného výběru i bez ocenění
--   not_calculable         ostatní (pojistka, nemá nastat)
-- Upozornění (severity 'warning'): držba je spočítaná, ale s výhradou.
--   artificial_withdrawal  ukončené držbě chybí závěrečný výběr, výpočet
--                          dosadil výběr poslední známé hodnoty (detail: částka a den)
--   flows_before_takeover  toky před datem převzetí: hodnota převzetí se
--                          počítá jako ocenění, rozdíl proti tokům jako zisk
--   income_on_accumulating výnos (kupón, dividenda) u akumulačního produktu:
--                          reinvestovaný výnos je už v ocenění, započetl by se dvakrát
--   xirr_not_found         XIRR za některé období nemá řešení (detail: období)
-- Pozor: držba se starším platným výpočtem v reportu zůstává (s původním
-- as_of_date) a zároveň je uvedena zde jako chyba.
-- account_product_issues: celá držba, plní refresh_metrics() z calc.sql
-- (obdoba account_product_metrics).
-- rpt_calc_issues: výstup pro BI po klientech se jmény, jen produkty
-- s is_in_portfolio a aktivní klienti jako ostatní výstupy; staví ho
-- refresh_reports() z account_product_issues.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS account_product_issues (
    account_product_id BIGINT  NOT NULL REFERENCES account_products(id) ON DELETE CASCADE,
    advisor_id         BIGINT  NOT NULL REFERENCES users(id),
    currency_code      CHAR(3) NOT NULL REFERENCES currencies(code),
    as_of_date         DATE    NOT NULL,
    issue              TEXT    NOT NULL,
    severity           TEXT    GENERATED ALWAYS AS (
                           CASE WHEN issue IN ('artificial_withdrawal', 'flows_before_takeover',
                                               'income_on_accumulating', 'xirr_not_found',
                                               'twr_gap')
                                THEN 'warning' ELSE 'error' END) STORED,
    detail             TEXT,
    calculated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT account_product_issues_issue_check CHECK (issue IN (
        'no_data', 'no_valuation', 'missing_rate', 'missing_withdrawal', 'not_calculable',
        'artificial_withdrawal', 'flows_before_takeover', 'income_on_accumulating', 'xirr_not_found',
        'twr_gap')),
    PRIMARY KEY (account_product_id, currency_code, issue)   -- zároveň index pro kaskádu
);

CREATE INDEX IF NOT EXISTS account_product_issues_advisor_idx
    ON account_product_issues (advisor_id);

-- Starší databáze: tabulka měla jen chyby, jednu na držbu.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema = 'public' AND table_name = 'account_product_issues'
                     AND column_name = 'severity') THEN
        ALTER TABLE account_product_issues
            DROP CONSTRAINT account_product_issues_issue_check,
            ADD CONSTRAINT account_product_issues_issue_check CHECK (issue IN (
                'no_data', 'no_valuation', 'missing_rate', 'missing_withdrawal', 'not_calculable',
                'artificial_withdrawal', 'flows_before_takeover', 'income_on_accumulating', 'xirr_not_found',
                'twr_gap')),
            ADD COLUMN severity TEXT GENERATED ALWAYS AS (
                CASE WHEN issue IN ('artificial_withdrawal', 'flows_before_takeover',
                                    'income_on_accumulating', 'xirr_not_found', 'twr_gap')
                     THEN 'warning' ELSE 'error' END) STORED,
            ADD COLUMN detail TEXT,
            DROP CONSTRAINT account_product_issues_pkey,
            ADD PRIMARY KEY (account_product_id, currency_code, issue);
    END IF;
END $$;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conname = 'account_product_issues_issue_check'
                     AND conrelid = 'public.account_product_issues'::regclass
                     AND pg_get_constraintdef(oid) LIKE '%twr_gap%') THEN
        ALTER TABLE account_product_issues
            DROP CONSTRAINT account_product_issues_issue_check,
            ADD CONSTRAINT account_product_issues_issue_check CHECK (issue IN (
                'no_data', 'no_valuation', 'missing_rate', 'missing_withdrawal', 'not_calculable',
                'artificial_withdrawal', 'flows_before_takeover', 'income_on_accumulating', 'xirr_not_found',
                'twr_gap')),
            DROP COLUMN severity,
            ADD COLUMN severity TEXT GENERATED ALWAYS AS (
                CASE WHEN issue IN ('artificial_withdrawal', 'flows_before_takeover',
                                    'income_on_accumulating', 'xirr_not_found', 'twr_gap')
                     THEN 'warning' ELSE 'error' END) STORED;
    END IF;
END $$;

-- Starší databáze: rpt_calc_issues byl seznam držeb bez klienta. Řádky se
-- přesunou do account_product_issues, výstup se založí znovu a naplní ho
-- další refresh_reports().
DO $$
BEGIN
    IF to_regclass('public.rpt_calc_issues') IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'rpt_calc_issues'
          AND column_name = 'client_id') THEN
        INSERT INTO account_product_issues
            (account_product_id, advisor_id, currency_code, as_of_date, issue, calculated_at)
        SELECT account_product_id, advisor_id, currency_code, as_of_date, issue, refreshed_at
        FROM rpt_calc_issues
        ON CONFLICT DO NOTHING;
        DROP TABLE rpt_calc_issues;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS rpt_calc_issues (
    advisor_id         BIGINT  NOT NULL,
    client_id          BIGINT  NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    client_name        TEXT,
    account_id         BIGINT  NOT NULL,
    account_name       TEXT,
    account_product_id BIGINT  NOT NULL REFERENCES account_products(id) ON DELETE CASCADE,
    product_id         BIGINT  NOT NULL,
    product_title      TEXT,
    currency_code      CHAR(3) NOT NULL,
    as_of_date         DATE    NOT NULL,
    severity           TEXT    NOT NULL,      -- error | warning
    issue              TEXT    NOT NULL,      -- kódy viz account_product_issues
    detail             TEXT,
    refreshed_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, account_product_id, currency_code, issue)   -- zároveň index pro kaskádu z clients
);

-- Starší databáze: výstup měl jen chyby, jednu na držbu a klienta. Řádky
-- zůstanou jako chyby, další refresh_reports() výstup přestaví.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_schema = 'public' AND table_name = 'rpt_calc_issues'
                     AND column_name = 'severity') THEN
        ALTER TABLE rpt_calc_issues
            DROP CONSTRAINT rpt_calc_issues_issue_check,
            ADD COLUMN severity TEXT NOT NULL DEFAULT 'error',
            ADD COLUMN detail TEXT,
            DROP CONSTRAINT rpt_calc_issues_pkey,
            ADD PRIMARY KEY (client_id, account_product_id, currency_code, issue);
        ALTER TABLE rpt_calc_issues ALTER COLUMN severity DROP DEFAULT;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS rpt_calc_issues_advisor_idx
    ON rpt_calc_issues (advisor_id);
CREATE INDEX IF NOT EXISTS rpt_calc_issues_ap_idx
    ON rpt_calc_issues (account_product_id);                    -- kaskáda z account_products


-- ---------------------------------------------------------
-- Výstupy pro BI: ostatní majetek, dluhy a čisté jmění klienta
-- Plní refresh_reports() z calc.sql. Částky podílem klienta v měně
-- výpočtu, přepočtené kurzem ke dni ocenění / zůstatku (stejně jako držby).
-- Hodnota NULL = chybí kurz; položka se do součtu nezapočítá a souhrn ji
-- vykáže ve sloupci unconverted_count.
--   majetek: poslední ocenění do data výpočtu, jinak pořizovací cena
--   dluh:    poslední zůstatek do data výpočtu, jinak jistina
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS rpt_client_assets (
    advisor_id          BIGINT  NOT NULL,
    client_id           BIGINT  NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    asset_id            BIGINT  NOT NULL REFERENCES assets(id)  ON DELETE CASCADE,
    currency_code       CHAR(3) NOT NULL,
    as_of_date          DATE    NOT NULL,
    title               TEXT,
    asset_class_name    TEXT,
    asset_subclass_name TEXT,
    is_investment       BOOLEAN,
    ownership_share     NUMERIC,
    value               NUMERIC,                  -- podíl klienta v měně výpočtu
    value_date          DATE,
    value_source        TEXT NOT NULL CHECK (value_source IN ('valuation', 'purchase')),
    refreshed_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, asset_id, currency_code)
);

CREATE INDEX IF NOT EXISTS rpt_client_assets_advisor_idx ON rpt_client_assets (advisor_id);
CREATE INDEX IF NOT EXISTS rpt_client_assets_asset_idx   ON rpt_client_assets (asset_id);

CREATE TABLE IF NOT EXISTS rpt_client_liabilities (
    advisor_id          BIGINT  NOT NULL,
    client_id           BIGINT  NOT NULL REFERENCES clients(id)     ON DELETE CASCADE,
    liability_id        BIGINT  NOT NULL REFERENCES liabilities(id) ON DELETE CASCADE,
    currency_code       CHAR(3) NOT NULL,
    as_of_date          DATE    NOT NULL,
    title               TEXT,
    liability_type_name TEXT,
    ownership_share     NUMERIC,
    balance             NUMERIC,                  -- podíl klienta v měně výpočtu (kladné číslo)
    balance_date        DATE,
    balance_source      TEXT NOT NULL CHECK (balance_source IN ('balance', 'principal')),
    refreshed_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, liability_id, currency_code)
);

CREATE INDEX IF NOT EXISTS rpt_client_liabilities_advisor_idx   ON rpt_client_liabilities (advisor_id);
CREATE INDEX IF NOT EXISTS rpt_client_liabilities_liability_idx ON rpt_client_liabilities (liability_id);

CREATE TABLE IF NOT EXISTS rpt_client_net_worth (
    advisor_id        BIGINT  NOT NULL,
    client_id         BIGINT  NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    client_name       TEXT,
    currency_code     CHAR(3) NOT NULL,
    as_of_date        DATE    NOT NULL,
    investments_value NUMERIC NOT NULL,           -- součet end_value z rpt_portfolio_products
    assets_value      NUMERIC NOT NULL,
    liabilities_value NUMERIC NOT NULL,
    net_worth         NUMERIC NOT NULL,           -- investments + assets - liabilities
    asset_count       INT     NOT NULL,
    liability_count   INT     NOT NULL,
    unconverted_count INT     NOT NULL,           -- položky bez kurzu, v součtech chybí
    refreshed_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, currency_code)
);

CREATE INDEX IF NOT EXISTS rpt_client_net_worth_advisor_idx ON rpt_client_net_worth (advisor_id);


-- ---------------------------------------------------------
-- Jména pro přímý přístup z BI
-- BI čte jen výstupy rpt_* (upgrade.sql), proto každý výstup nese jméno
-- klienta přímo, u produktů i účet a název produktu; report se tak dá
-- filtrovat podle jména bez spojování se vstupními tabulkami. Jména se
-- obnovují s výstupy (refresh_reports): přejmenování se v reportu projeví
-- po dalším přepočtu. rpt_portfolio_products, rpt_portfolio_summary,
-- rpt_client_net_worth a rpt_calc_issues je mají v definici výše, výhled
-- portfolia (rpt_client_projection*) v projection.sql.
-- ---------------------------------------------------------
ALTER TABLE rpt_product_timeseries
    ADD COLUMN IF NOT EXISTS client_name   TEXT,
    ADD COLUMN IF NOT EXISTS account_name  TEXT,
    ADD COLUMN IF NOT EXISTS product_title TEXT;
ALTER TABLE rpt_portfolio_timeseries ADD COLUMN IF NOT EXISTS client_name TEXT;
ALTER TABLE rpt_client_allocation    ADD COLUMN IF NOT EXISTS client_name TEXT;
ALTER TABLE rpt_client_assets        ADD COLUMN IF NOT EXISTS client_name TEXT;
ALTER TABLE rpt_client_liabilities   ADD COLUMN IF NOT EXISTS client_name TEXT;


-- RLS zapnout hned: bez politiky z security.sql výstupy nikdo kromě
-- vlastníka nevidí (Read Only profil čte celou databázi).
ALTER TABLE account_product_issues ENABLE ROW LEVEL SECURITY;
ALTER TABLE rpt_calc_issues        ENABLE ROW LEVEL SECURITY;
ALTER TABLE rpt_client_assets      ENABLE ROW LEVEL SECURITY;
ALTER TABLE rpt_client_liabilities ENABLE ROW LEVEL SECURITY;
ALTER TABLE rpt_client_net_worth   ENABLE ROW LEVEL SECURITY;
ALTER TABLE account_product_metrics ENABLE ROW LEVEL SECURITY;
ALTER TABLE rpt_portfolio_products  ENABLE ROW LEVEL SECURITY;
ALTER TABLE rpt_portfolio_summary   ENABLE ROW LEVEL SECURITY;
ALTER TABLE rpt_product_timeseries  ENABLE ROW LEVEL SECURITY;
ALTER TABLE rpt_portfolio_timeseries ENABLE ROW LEVEL SECURITY;
ALTER TABLE rpt_client_allocation   ENABLE ROW LEVEL SECURITY;

COMMIT;
