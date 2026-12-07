-- =========================================================
-- Metric tables and BI outputs (PostgreSQL 13). Safe to rerun.
-- =========================================================
BEGIN;

ALTER TABLE account_products
    ADD COLUMN IF NOT EXISTS is_in_portfolio BOOLEAN NOT NULL DEFAULT TRUE;

-- Direction of each flow type used by the calculation.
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
ALTER TABLE flow_types
    DROP CONSTRAINT IF EXISTS flow_types_direction_check,
    ADD CONSTRAINT flow_types_direction_check
        CHECK (direction IN ('deposit', 'withdrawal', 'final_withdrawal', 'income', 'none'));


-- ---------------------------------------------------------
-- Metrics of each holding, filled by refresh_metrics().
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS account_product_metrics (
    account_product_id BIGINT  NOT NULL REFERENCES account_products(id) ON DELETE CASCADE,
    advisor_id         BIGINT  NOT NULL REFERENCES users(id),
    as_of_date         DATE    NOT NULL,
    currency_code      CHAR(3) NOT NULL REFERENCES currencies(code),

    start_date         DATE,
    end_value_date     DATE,
    initial_value      NUMERIC NOT NULL DEFAULT 0,
    deposits           NUMERIC NOT NULL DEFAULT 0,
    withdrawals        NUMERIC NOT NULL DEFAULT 0,
    income             NUMERIC NOT NULL DEFAULT 0,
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

    xirr               NUMERIC,
    twr                NUMERIC,
    twr_annualized     NUMERIC,

    calculated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_product_id, currency_code, as_of_date)
);

CREATE INDEX IF NOT EXISTS account_product_metrics_advisor_idx
    ON account_product_metrics (advisor_id, as_of_date);


-- ---------------------------------------------------------
-- BI output: products in client portfolios.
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
-- BI output: portfolio summary per client.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS rpt_portfolio_summary (
    advisor_id            BIGINT  NOT NULL,
    client_id             BIGINT  NOT NULL,
    client_name           TEXT,
    currency_code         CHAR(3) NOT NULL,
    as_of_date            DATE    NOT NULL,
    start_date            DATE,
    end_value_date        DATE,
    oldest_end_value_date DATE,
    holding_years         NUMERIC,
    account_count         INT,
    product_count         INT,
    active_product_count  INT,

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
    PRIMARY KEY (client_id, currency_code)
);

CREATE INDEX IF NOT EXISTS rpt_portfolio_summary_advisor_idx
    ON rpt_portfolio_summary (advisor_id);


-- ---------------------------------------------------------
-- BI output: time series for charts.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS rpt_product_timeseries (
    advisor_id         BIGINT  NOT NULL,
    client_id          BIGINT  NOT NULL,
    account_product_id BIGINT  NOT NULL,
    currency_code      CHAR(3) NOT NULL,
    value_date         DATE    NOT NULL,
    value              NUMERIC,
    initial_value      NUMERIC,
    cum_deposits       NUMERIC,
    cum_withdrawals    NUMERIC,
    cum_income         NUMERIC,
    net_invested       NUMERIC,
    gain               NUMERIC,
    twr                NUMERIC,
    drawdown           NUMERIC,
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
    value              NUMERIC,
    initial_value      NUMERIC,
    cum_deposits       NUMERIC,
    cum_withdrawals    NUMERIC,
    cum_income         NUMERIC,
    net_invested       NUMERIC,
    gain               NUMERIC,
    twr                NUMERIC,
    drawdown           NUMERIC,
    refreshed_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, currency_code, value_date)
);

CREATE INDEX IF NOT EXISTS rpt_portfolio_timeseries_advisor_idx
    ON rpt_portfolio_timeseries (advisor_id);


-- ---------------------------------------------------------
-- BI output: allocation and returns per item.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS rpt_client_allocation (
    advisor_id   BIGINT  NOT NULL,
    client_id    BIGINT  NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    dimension    TEXT    NOT NULL CHECK (dimension IN ('region', 'currency', 'class', 'subclass')),
    item_code    TEXT    NOT NULL,
    item_name    TEXT    NOT NULL,
    sort_order   INT,
    value_czk    NUMERIC NOT NULL,
    weight       NUMERIC NOT NULL,
    as_of_date   DATE    NOT NULL,
    refreshed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, dimension, item_code)
);

CREATE INDEX IF NOT EXISTS rpt_client_allocation_advisor_idx
    ON rpt_client_allocation (advisor_id);

ALTER TABLE rpt_client_allocation DROP CONSTRAINT IF EXISTS rpt_client_allocation_dimension_check;
ALTER TABLE rpt_client_allocation ADD CONSTRAINT rpt_client_allocation_dimension_check
    CHECK (dimension IN ('region', 'currency', 'class', 'subclass'));

ALTER TABLE rpt_client_allocation
    ADD COLUMN IF NOT EXISTS parent_code    TEXT,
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
-- Columns for the last 1, 3 and 5 years.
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
-- Issues found by the calculation: errors and warnings.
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
    PRIMARY KEY (account_product_id, currency_code, issue)
);

CREATE INDEX IF NOT EXISTS account_product_issues_advisor_idx
    ON account_product_issues (advisor_id);

-- Older databases: upgrade of the issue table.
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

-- Older databases: move old issue rows.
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
    severity           TEXT    NOT NULL,
    issue              TEXT    NOT NULL,
    detail             TEXT,
    refreshed_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, account_product_id, currency_code, issue)
);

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
    ON rpt_calc_issues (account_product_id);


-- ---------------------------------------------------------
-- BI outputs: other assets, liabilities and net worth.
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
    value               NUMERIC,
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
    balance             NUMERIC,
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
    investments_value NUMERIC NOT NULL,
    assets_value      NUMERIC NOT NULL,
    liabilities_value NUMERIC NOT NULL,
    net_worth         NUMERIC NOT NULL,
    asset_count       INT     NOT NULL,
    liability_count   INT     NOT NULL,
    unconverted_count INT     NOT NULL,
    refreshed_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (client_id, currency_code)
);

CREATE INDEX IF NOT EXISTS rpt_client_net_worth_advisor_idx ON rpt_client_net_worth (advisor_id);


-- ---------------------------------------------------------
-- Client, account and product names in the outputs.
-- ---------------------------------------------------------
ALTER TABLE rpt_product_timeseries
    ADD COLUMN IF NOT EXISTS client_name   TEXT,
    ADD COLUMN IF NOT EXISTS account_name  TEXT,
    ADD COLUMN IF NOT EXISTS product_title TEXT;
ALTER TABLE rpt_portfolio_timeseries ADD COLUMN IF NOT EXISTS client_name TEXT;
ALTER TABLE rpt_client_allocation    ADD COLUMN IF NOT EXISTS client_name TEXT;
ALTER TABLE rpt_client_assets        ADD COLUMN IF NOT EXISTS client_name TEXT;
ALTER TABLE rpt_client_liabilities   ADD COLUMN IF NOT EXISTS client_name TEXT;


-- Row level security.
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
