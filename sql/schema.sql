-- =========================================================
-- Users
-- =========================================================
CREATE TABLE users (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    email      TEXT NOT NULL UNIQUE,
    is_admin   BOOLEAN NOT NULL DEFAULT FALSE,
    is_active  BOOLEAN NOT NULL DEFAULT TRUE,
    created_at timestamptz NOT NULL DEFAULT now()
);


-- =========================================================
-- Currencies and exchange rates
-- =========================================================
CREATE TABLE currencies (
    code       CHAR(3) PRIMARY KEY,
    name       TEXT NOT NULL,
    minor_unit SMALLINT NOT NULL DEFAULT 2,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE exchange_rates (
    currency_code CHAR(3) NOT NULL REFERENCES currencies(code),
    rate_date     DATE    NOT NULL,
    rate          NUMERIC NOT NULL CHECK (rate > 0),
    source        VARCHAR(50),
    created_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (currency_code, rate_date),
    CONSTRAINT exchange_rates_not_base CHECK (currency_code <> 'CZK')
);


-- =========================================================
-- Shared dictionaries
-- =========================================================
CREATE TABLE account_types (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name              TEXT NOT NULL UNIQUE,
    is_tax_advantaged BOOLEAN NOT NULL DEFAULT FALSE,
    created_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE product_classes (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code       varchar(50) NOT NULL UNIQUE,
    name       TEXT NOT NULL,
    sort_order INT,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE regions (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code       varchar(50) NOT NULL UNIQUE,
    name       TEXT NOT NULL,
    sort_order INT,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE asset_classes (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code       TEXT NOT NULL UNIQUE,
    name       TEXT NOT NULL,
    sort_order INT,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE asset_subclasses (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset_class_id BIGINT NOT NULL REFERENCES asset_classes(id),
    code           TEXT NOT NULL UNIQUE,
    name           TEXT NOT NULL,
    is_investment  BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order     INT,
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (asset_class_id, name)
);

CREATE TABLE liability_types (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code       TEXT NOT NULL UNIQUE,
    name       TEXT NOT NULL,
    sort_order INT,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE flow_types (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code       TEXT NOT NULL UNIQUE,
    name       TEXT NOT NULL,
    direction  TEXT NOT NULL CHECK (direction IN ('deposit', 'withdrawal', 'final_withdrawal', 'income', 'none')),
    sort_order INT,
    created_at timestamptz NOT NULL DEFAULT now()
);


-- =========================================================
-- Catalogues shared or private to an advisor
-- =========================================================
CREATE TABLE institutions (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    advisor_id       BIGINT REFERENCES users(id),
    name             TEXT NOT NULL,
    institution_type TEXT,
    country_code     CHAR(2),
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE buckets (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    advisor_id BIGINT REFERENCES users(id),
    name       TEXT NOT NULL,
    sort_order INT,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE products (
    id                     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    advisor_id             BIGINT REFERENCES users(id),
    title                  TEXT NOT NULL,
    isin                   CHAR(12) CHECK (isin ~ '^[A-Z]{2}[A-Z0-9]{9}[0-9]$'),
    ticker                 TEXT,
    product_class_id       BIGINT NOT NULL REFERENCES product_classes(id),
    producer_id            BIGINT REFERENCES institutions(id),
    currency_code          CHAR(3) NOT NULL REFERENCES currencies(code),
    is_currency_hedged     BOOLEAN NOT NULL DEFAULT FALSE,
    strategy               TEXT,
    valid_from             DATE,
    valid_to               DATE,

    risk_level             SMALLINT CHECK (risk_level BETWEEN 1 AND 7),
    min_horizon_years      NUMERIC  CHECK (min_horizon_years >= 0),
    lock_up_years          NUMERIC  CHECK (lock_up_years >= 0),
    liquidity_days         SMALLINT CHECK (liquidity_days >= 0),
    min_investment         NUMERIC  CHECK (min_investment >= 0),
    distribution_frequency SMALLINT CHECK (distribution_frequency >= 0),
    valuation_method       TEXT,

    entry_fee              NUMERIC CHECK (entry_fee >= 0),
    management_fee         NUMERIC CHECK (management_fee >= 0),
    performance_fee        NUMERIC CHECK (performance_fee >= 0),
    performance_hurdle     NUMERIC,
    ter                    NUMERIC CHECK (ter >= 0),

    ms_category            TEXT,
    ms_star_rating         SMALLINT CHECK (ms_star_rating BETWEEN 1 AND 5),
    ms_medalist_rating     TEXT CHECK (ms_medalist_rating IN
                               ('Gold', 'Silver', 'Bronze', 'Neutral', 'Negative')),
    ms_esg_globes          SMALLINT CHECK (ms_esg_globes BETWEEN 1 AND 5),

    aum                    NUMERIC CHECK (aum >= 0),
    aum_date               DATE,

    created_at             timestamptz NOT NULL DEFAULT now(),
    updated_at             timestamptz NOT NULL DEFAULT now(),

    CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from)
);


CREATE TABLE product_region_weights (
    product_id BIGINT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    region_id  BIGINT NOT NULL REFERENCES regions(id),
    as_of_date DATE   NOT NULL,
    weight     NUMERIC NOT NULL CHECK (weight >= 0 AND weight <= 1),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (product_id, region_id, as_of_date)
);

CREATE TABLE product_currency_weights (
    product_id    BIGINT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    currency_code CHAR(3) REFERENCES currencies(code),
    as_of_date    DATE   NOT NULL,
    weight        NUMERIC NOT NULL CHECK (weight >= 0 AND weight <= 1),
    created_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (product_id, currency_code, as_of_date)
);


-- =========================================================
-- Advisor data
-- =========================================================
CREATE TABLE clients (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    advisor_id  BIGINT NOT NULL REFERENCES users(id),
    first_name  TEXT NOT NULL,
    last_name   TEXT NOT NULL,
    birth_date  DATE,
    email       TEXT,
    phone       TEXT,
    note        TEXT,
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE assets (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    advisor_id        BIGINT NOT NULL REFERENCES users(id),
    currency_code     CHAR(3) NOT NULL REFERENCES currencies(code),
    title             VARCHAR(100) NOT NULL,
    purchase_value    NUMERIC NOT NULL,
    purchase_date     DATE,
    asset_subclass_id BIGINT NOT NULL REFERENCES asset_subclasses(id),
    is_managed        BOOLEAN,
    note              TEXT,
    created_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE asset_valuations (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    asset_id       BIGINT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
    currency_code  CHAR(3) NOT NULL REFERENCES currencies(code),
    valuation_date DATE NOT NULL,
    value          NUMERIC NOT NULL CHECK (value >= 0),
    source         TEXT,
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (asset_id, valuation_date)
);

CREATE TABLE accounts (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    advisor_id      BIGINT NOT NULL REFERENCES users(id),
    name            VARCHAR(100),
    account_number  TEXT NOT NULL,
    institution_id  BIGINT NULL REFERENCES institutions(id),
    account_type_id BIGINT NULL REFERENCES account_types(id),
    currency_code   CHAR(3) NOT NULL REFERENCES currencies(code),
    opened_at       DATE,
    note            TEXT,
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (advisor_id, institution_id, account_number)
);

CREATE TABLE liabilities (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    advisor_id          BIGINT NOT NULL REFERENCES users(id),
    title               TEXT NOT NULL,
    liability_type_id   BIGINT NOT NULL REFERENCES liability_types(id),
    institution_id      BIGINT REFERENCES institutions(id),
    currency_code       CHAR(3) NOT NULL REFERENCES currencies(code),
    principal_amount    NUMERIC NOT NULL CHECK (principal_amount > 0),
    interest_rate       NUMERIC,
    monthly_payment     NUMERIC,
    start_date          DATE,
    maturity_date       DATE,
    fixation_end_date   DATE,
    collateral_asset_id BIGINT REFERENCES assets(id) ON DELETE SET NULL,
    note                TEXT,
    created_at          timestamptz NOT NULL DEFAULT now()
);


-- =========================================================
-- Child tables
-- =========================================================
CREATE TABLE account_products (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id          BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    product_id          BIGINT NOT NULL REFERENCES products(id),
    currency_code       CHAR(3) NOT NULL REFERENCES currencies(code),
    bucket_id           BIGINT REFERENCES buckets(id),
    is_in_portfolio BOOLEAN NOT NULL DEFAULT TRUE,

    is_managed          BOOLEAN NOT NULL DEFAULT TRUE,
    is_in_decumulation  BOOLEAN NOT NULL DEFAULT FALSE,
    is_secured          BOOLEAN NOT NULL DEFAULT FALSE,
    valuation_method    TEXT,

    start_date          DATE,
    takeover_date       DATE,
    takeover_value      NUMERIC CHECK (takeover_value >= 0),
    end_date            DATE,

    one_time_investment NUMERIC  CHECK (one_time_investment >= 0),
    regular_investment  NUMERIC  CHECK (regular_investment >= 0),
    payments_per_year   SMALLINT CHECK (payments_per_year > 0),
    entry_fee           NUMERIC  CHECK (entry_fee >= 0),

    note                TEXT,
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),

    CHECK (end_date IS NULL OR start_date IS NULL OR end_date >= start_date)
);

CREATE TABLE asset_ownership (
    asset_id        BIGINT NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
    client_id       BIGINT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    ownership_share NUMERIC NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    CHECK (ownership_share > 0 AND ownership_share <= 1),
    PRIMARY KEY (asset_id, client_id)
);

CREATE TABLE account_ownership (
    account_id      BIGINT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    client_id       BIGINT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    ownership_share NUMERIC NOT NULL DEFAULT 1,
    created_at      timestamptz NOT NULL DEFAULT now(),
    CHECK (ownership_share > 0 AND ownership_share <= 1),
    PRIMARY KEY (account_id, client_id)
);

CREATE TABLE liability_balances (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    liability_id BIGINT NOT NULL REFERENCES liabilities(id) ON DELETE CASCADE,
    balance_date DATE NOT NULL,
    balance      NUMERIC NOT NULL CHECK (balance >= 0),
    source       TEXT,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (liability_id, balance_date)
);

CREATE TABLE liability_ownership (
    liability_id    BIGINT NOT NULL REFERENCES liabilities(id) ON DELETE CASCADE,
    client_id       BIGINT NOT NULL REFERENCES clients(id) ON DELETE CASCADE,
    ownership_share NUMERIC NOT NULL DEFAULT 1
        CHECK (ownership_share > 0 AND ownership_share <= 1),
    PRIMARY KEY (liability_id, client_id)
);

CREATE TABLE account_product_valuations (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_product_id BIGINT NOT NULL REFERENCES account_products(id) ON DELETE CASCADE,
    currency_code      CHAR(3) NOT NULL REFERENCES currencies(code),
    valuation_date     DATE NOT NULL,
    value              NUMERIC NOT NULL,
    source             VARCHAR(100),
    created_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (account_product_id, valuation_date)
);

CREATE TABLE account_product_flows (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_product_id BIGINT NOT NULL REFERENCES account_products(id) ON DELETE CASCADE,
    currency_code      CHAR(3) NOT NULL REFERENCES currencies(code),
    flow_type_id       BIGINT NOT NULL REFERENCES flow_types(id),
    flow_date          DATE NOT NULL,
    value              NUMERIC NOT NULL,
    source             VARCHAR(100),
    created_at         timestamptz NOT NULL DEFAULT now()
);


-- =========================================================
-- Indexes
-- =========================================================

CREATE UNIQUE INDEX institutions_name_shared_uq
    ON institutions (name) WHERE advisor_id IS NULL;
CREATE UNIQUE INDEX institutions_name_private_uq
    ON institutions (advisor_id, name) WHERE advisor_id IS NOT NULL;

CREATE UNIQUE INDEX buckets_name_shared_uq
    ON buckets (name) WHERE advisor_id IS NULL;
CREATE UNIQUE INDEX buckets_name_private_uq
    ON buckets (advisor_id, name) WHERE advisor_id IS NOT NULL;

CREATE UNIQUE INDEX products_isin_shared_uq
    ON products (isin) WHERE advisor_id IS NULL;
CREATE UNIQUE INDEX products_isin_private_uq
    ON products (advisor_id, isin) WHERE advisor_id IS NOT NULL;

CREATE UNIQUE INDEX accounts_account_number_no_institution_uq
    ON accounts (advisor_id, account_number) WHERE institution_id IS NULL;

CREATE INDEX clients_advisor_id_idx     ON clients (advisor_id);
CREATE INDEX assets_advisor_id_idx      ON assets (advisor_id);
CREATE INDEX liabilities_advisor_id_idx ON liabilities (advisor_id);

CREATE INDEX products_product_class_id_idx   ON products (product_class_id);
CREATE INDEX products_producer_id_idx        ON products (producer_id);
CREATE INDEX account_products_account_id_idx ON account_products (account_id);
CREATE INDEX account_products_product_id_idx ON account_products (product_id);
CREATE INDEX account_products_bucket_id_idx  ON account_products (bucket_id);
CREATE INDEX asset_ownership_client_idx      ON asset_ownership (client_id);
CREATE INDEX account_ownership_client_idx    ON account_ownership (client_id);
CREATE INDEX liability_ownership_client_idx  ON liability_ownership (client_id);
CREATE INDEX account_product_flows_ap_date_idx
    ON account_product_flows (account_product_id, flow_date);
