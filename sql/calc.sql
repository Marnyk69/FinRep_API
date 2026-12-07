-- =========================================================
-- Return calculations (PostgreSQL 13). Run after reporting.sql; safe to rerun.
-- =========================================================
BEGIN;
SET LOCAL client_min_messages = warning;

-- Objects from earlier versions.
DROP PROCEDURE IF EXISTS refresh_portfolio_summary();
DROP PROCEDURE IF EXISTS refresh_metrics(DATE, CHAR(3));
DROP PROCEDURE IF EXISTS refresh_reports();
DROP FUNCTION IF EXISTS calc_portfolio_returns(BIGINT, CHAR(3), INT[]);
DROP FUNCTION IF EXISTS calc_account_product_metrics(BIGINT, DATE, CHAR(3));
DROP TYPE IF EXISTS holding_event CASCADE;
DROP TYPE IF EXISTS return_metrics CASCADE;


-- ---------------------------------------------------------
-- Currency conversion with the latest ČNB rate, at most 7 days old.
-- ---------------------------------------------------------

-- Older databases kept rates against EUR: convert them to CZK once.
DO $$
DECLARE l_dropped TEXT;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'exchange_rates_not_base'
               AND conrelid = 'public.exchange_rates'::regclass) THEN
        RETURN;
    END IF;
    CREATE TEMP TABLE old_rates ON COMMIT DROP AS SELECT * FROM public.exchange_rates;
    DELETE FROM public.exchange_rates;
    INSERT INTO public.exchange_rates (currency_code, rate_date, rate, source, created_at)
    SELECT 'EUR', o.rate_date, o.rate, o.source, o.created_at
    FROM old_rates o WHERE o.currency_code = 'CZK'
    UNION ALL
    SELECT o.currency_code, o.rate_date, round(k.rate / o.rate, 10), o.source, o.created_at
    FROM old_rates o
    CROSS JOIN LATERAL (SELECT c.rate FROM old_rates c
                        WHERE c.currency_code = 'CZK'
                          AND c.rate_date <= o.rate_date AND c.rate_date >= o.rate_date - 7
                        ORDER BY c.rate_date DESC LIMIT 1) k
    WHERE o.currency_code NOT IN ('CZK', 'EUR');
    SELECT string_agg(o.currency_code || ' ' || o.rate_date, ', ' ORDER BY o.currency_code, o.rate_date)
    INTO l_dropped
    FROM old_rates o
    WHERE o.currency_code NOT IN ('CZK', 'EUR')
      AND NOT EXISTS (SELECT 1 FROM public.exchange_rates n
                      WHERE n.currency_code = o.currency_code AND n.rate_date = o.rate_date);
    IF l_dropped IS NOT NULL THEN
        RAISE WARNING 'Kurzy bez kurzu koruny nejvýš 7 dní starého nešlo převést a byly smazány: %', l_dropped;
    END IF;
    ALTER TABLE public.exchange_rates
        ADD CONSTRAINT exchange_rates_not_base CHECK (currency_code <> 'CZK');
END $$;

CREATE OR REPLACE FUNCTION czk_rate(p_currency CHAR(3), p_date DATE)
RETURNS NUMERIC LANGUAGE sql STABLE AS $$
  SELECT CASE WHEN p_currency = 'CZK' THEN 1 ELSE (
    SELECT rate FROM exchange_rates
    WHERE currency_code = p_currency
      AND rate_date <= p_date AND rate_date >= p_date - 7
    ORDER BY rate_date DESC LIMIT 1)
  END
$$;

CREATE OR REPLACE FUNCTION convert_amount(p_amount NUMERIC, p_from CHAR(3),
                                          p_to CHAR(3), p_date DATE)
RETURNS NUMERIC LANGUAGE sql STABLE AS $$
  SELECT CASE WHEN p_from = p_to THEN p_amount
              ELSE p_amount * czk_rate(p_from, p_date) / czk_rate(p_to, p_date) END
$$;

DROP FUNCTION IF EXISTS eur_rate(CHAR(3), DATE);


-- ---------------------------------------------------------
-- XIRR, solved for the growth over the whole period.
-- ---------------------------------------------------------
DROP FUNCTION IF EXISTS xirr_npv(DOUBLE PRECISION, DOUBLE PRECISION[], DOUBLE PRECISION[]);
CREATE FUNCTION xirr_npv(
    p_u DOUBLE PRECISION, p_s DOUBLE PRECISION[], p_a DOUBLE PRECISION[])
RETURNS DOUBLE PRECISION
LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    l_sum DOUBLE PRECISION := 0;
    i     INT;
BEGIN
    FOR i IN 1..array_length(p_a, 1) LOOP
        l_sum := l_sum + p_a[i] * exp(-p_u * p_s[i]);
    END LOOP;
    RETURN l_sum;
END
$$;


CREATE OR REPLACE FUNCTION xirr_log_growth(p_dates DATE[], p_amounts NUMERIC[])
RETURNS DOUBLE PRECISION
LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    c_limit CONSTANT DOUBLE PRECISION := 50;
    c_step  CONSTANT DOUBLE PRECISION := 0.25;
    n       INT := coalesce(array_length(p_amounts, 1), 0);
    d1      DATE;
    T       DOUBLE PRECISION;
    s       DOUBLE PRECISION[];
    a       DOUBLE PRECISION[];
    u0      DOUBLE PRECISION;
    u       DOUBLE PRECISION;
    u_new   DOUBLE PRECISION;
    f       DOUBLE PRECISION;
    df      DOUBLE PRECISION;
    x       DOUBLE PRECISION;
    f_x     DOUBLE PRECISION;
    right_u DOUBLE PRECISION;
    right_f DOUBLE PRECISION;
    left_u  DOUBLE PRECISION;
    left_f  DOUBLE PRECISION;
    lo      DOUBLE PRECISION;
    hi      DOUBLE PRECISION;
    f_lo    DOUBLE PRECISION;
    mid     DOUBLE PRECISION;
    f_mid   DOUBLE PRECISION;
    has_pos BOOLEAN := FALSE;
    has_neg BOOLEAN := FALSE;
    i       INT;
    k       INT;
BEGIN
    IF n < 2 OR n <> array_length(p_dates, 1) THEN
        RETURN NULL;
    END IF;

    SELECT min(d), (max(d) - min(d)) / 365.0 INTO d1, T FROM unnest(p_dates) AS d;
    IF T = 0 THEN
        RETURN NULL;
    END IF;
    FOR i IN 1..n LOOP
        s[i] := (p_dates[i] - d1) / 365.0 / T;
        a[i] := p_amounts[i];
        has_pos := has_pos OR a[i] > 0;
        has_neg := has_neg OR a[i] < 0;
    END LOOP;

    IF NOT has_neg THEN
        RETURN NULL;
    ELSIF NOT has_pos THEN
        RETURN '-Infinity';
    END IF;

    BEGIN
        -- Newton's method
        u0 := T * ln(1.1);
        u  := u0;
        FOR k IN 1..100 LOOP
            f  := 0;
            df := 0;
            FOR i IN 1..n LOOP
                f  := f  + a[i] * exp(-u * s[i]);
                df := df - a[i] * s[i] * exp(-u * s[i]);
            END LOOP;
            EXIT WHEN df = 0;
            u_new := u - f / df;
            EXIT WHEN abs(u_new) > c_limit OR u_new = 'NaN'::float8;
            IF abs(u_new - u) < 1e-12 THEN
                RETURN u_new;
            END IF;
            u := u_new;
        END LOOP;

        -- Nearest sign change around the estimate
        right_u := u0;
        right_f := xirr_npv(u0, s, a);
        left_u  := u0;
        left_f  := right_f;
        FOR k IN 1..ceil(2 * c_limit / c_step)::int LOOP
            IF right_u < c_limit THEN
                x   := least(u0 + k * c_step, c_limit);
                f_x := xirr_npv(x, s, a);
                IF sign(f_x) <> sign(right_f) THEN
                    lo := right_u; f_lo := right_f; hi := x;
                    EXIT;
                END IF;
                right_u := x; right_f := f_x;
            END IF;
            IF left_u > -c_limit THEN
                x   := greatest(u0 - k * c_step, -c_limit);
                f_x := xirr_npv(x, s, a);
                IF sign(f_x) <> sign(left_f) THEN
                    lo := x; f_lo := f_x; hi := left_u;
                    EXIT;
                END IF;
                left_u := x; left_f := f_x;
            END IF;
            EXIT WHEN right_u >= c_limit AND left_u <= -c_limit;
        END LOOP;
        IF lo IS NULL THEN
            RETURN NULL;
        END IF;

        -- Bisection
        FOR k IN 1..200 LOOP
            mid   := (lo + hi) / 2;
            f_mid := xirr_npv(mid, s, a);
            IF sign(f_mid) = sign(f_lo) THEN
                lo := mid; f_lo := f_mid;
            ELSE
                hi := mid;
            END IF;
            EXIT WHEN hi - lo < 1e-12;
        END LOOP;
        RETURN (lo + hi) / 2;
    EXCEPTION
        WHEN numeric_value_out_of_range OR division_by_zero THEN
            RETURN NULL;
    END;
END
$$;


CREATE OR REPLACE FUNCTION xirr(p_dates DATE[], p_amounts NUMERIC[])
RETURNS NUMERIC
LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    u DOUBLE PRECISION := xirr_log_growth(p_dates, p_amounts);
    T DOUBLE PRECISION;
BEGIN
    IF u = '-Infinity' THEN
        RETURN -1;
    END IF;
    SELECT (max(d) - min(d)) / 365.0 INTO T FROM unnest(p_dates) AS d;
    RETURN round((exp(u / T) - 1)::numeric, 10);
EXCEPTION
    WHEN numeric_value_out_of_range THEN
        RETURN NULL;
END
$$;


-- ---------------------------------------------------------
-- Types
-- ---------------------------------------------------------
CREATE TYPE holding_event AS (
    holding_id BIGINT,
    event_date DATE,
    kind       TEXT,
    amount     NUMERIC
);

CREATE TYPE return_metrics AS (
    start_date        DATE,
    end_value_date    DATE,
    initial_value     NUMERIC,
    deposits          NUMERIC,
    withdrawals       NUMERIC,
    income            NUMERIC,
    end_value         NUMERIC,
    xirr              NUMERIC,
    twr               NUMERIC,
    twr_annualized    NUMERIC,
    initial_value_1y  NUMERIC,
    net_deposits_1y   NUMERIC,
    income_1y         NUMERIC,
    gain_1y           NUMERIC,
    twr_1y            NUMERIC,
    xirr_1y           NUMERIC,
    initial_value_3y  NUMERIC,
    net_deposits_3y   NUMERIC,
    income_3y         NUMERIC,
    gain_3y           NUMERIC,
    twr_3y            NUMERIC,
    twr_3y_annualized NUMERIC,
    xirr_3y           NUMERIC,
    initial_value_5y  NUMERIC,
    net_deposits_5y   NUMERIC,
    income_5y         NUMERIC,
    gain_5y           NUMERIC,
    twr_5y            NUMERIC,
    twr_5y_annualized NUMERIC,
    xirr_5y           NUMERIC,
    twr_gap           TEXT
);


-- ---------------------------------------------------------
-- Events of one holding up to a date, in the calculation currency.
-- ---------------------------------------------------------
CREATE FUNCTION account_product_events(
    p_account_product_id BIGINT,
    p_as_of              DATE,
    p_currency           CHAR(3))
RETURNS SETOF holding_event
LANGUAGE plpgsql STABLE AS $$
DECLARE
    l_end_date  DATE;
    l_final     DATE;
    l_closed    DATE;
    l_vd        DATE[];
    l_vv        NUMERIC[];
    l_vc        CHAR(3)[];
    l_fd        DATE[];
    l_fa        NUMERIC[];
    l_fc        CHAR(3)[];
    l_fk        TEXT[];
    l_nv        INT;
    l_nf        INT;
    l_start     DATE;
    l_init      NUMERIC := 0;
    l_end       DATE;
    l_end_value NUMERIC;
    l_rest      NUMERIC;
    l_assumed   NUMERIC;
    l_issue     TEXT;
    i           INT;
BEGIN
    SELECT CASE WHEN ap.end_date <= p_as_of THEN ap.end_date END INTO l_end_date
    FROM account_products ap
    WHERE ap.id = p_account_product_id;
    IF NOT FOUND THEN
        RETURN;
    END IF;

    -- Flows
    SELECT array_agg(f.flow_date ORDER BY f.flow_date, f.id),
           array_agg(abs(f.value) ORDER BY f.flow_date, f.id),
           array_agg(f.currency_code ORDER BY f.flow_date, f.id),
           array_agg(CASE WHEN ft.direction = 'final_withdrawal' THEN 'withdrawal'
                          ELSE ft.direction END ORDER BY f.flow_date, f.id),
           max(f.flow_date) FILTER (WHERE ft.direction = 'final_withdrawal')
    INTO l_fd, l_fa, l_fc, l_fk, l_final
    FROM account_product_flows f
    JOIN flow_types ft ON ft.id = f.flow_type_id
    WHERE f.account_product_id = p_account_product_id
      AND f.flow_date <= p_as_of
      AND ft.direction <> 'none';

    l_closed := least(l_end_date, l_final);

    -- Valuations
    SELECT array_agg(s.d ORDER BY s.d), array_agg(s.val ORDER BY s.d), array_agg(s.cur ORDER BY s.d)
    INTO l_vd, l_vv, l_vc
    FROM (
        SELECT v.valuation_date AS d, v.value AS val, v.currency_code AS cur
        FROM account_product_valuations v
        WHERE v.account_product_id = p_account_product_id
        UNION ALL
        SELECT ap.takeover_date, ap.takeover_value, ap.currency_code
        FROM account_products ap
        WHERE ap.id = p_account_product_id
          AND ap.takeover_value IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM account_product_valuations v2
                          WHERE v2.account_product_id = ap.id
                            AND v2.valuation_date = ap.takeover_date)
    ) s
    WHERE s.d <= p_as_of
      AND (l_closed IS NULL OR s.d < l_closed);

    l_nv := coalesce(array_length(l_vd, 1), 0);
    l_nf := coalesce(array_length(l_fd, 1), 0);

    l_start := least(l_vd[1], l_fd[1]);
    IF l_start IS NULL THEN
        l_issue := 'no_data';
    ELSIF l_closed IS NOT NULL THEN
        l_end := greatest(l_closed, l_fd[l_nf]);
    ELSIF l_nv > 0 THEN
        l_end := l_vd[l_nv];
        l_nf  := (SELECT count(*) FROM unnest(l_fd) AS d WHERE d <= l_end);
    ELSE
        l_issue := 'no_valuation';
    END IF;

    -- Conversion
    IF l_issue IS NULL THEN
        FOR i IN 1..l_nv LOOP
            IF l_vc[i] <> p_currency THEN
                l_vv[i] := convert_amount(l_vv[i], l_vc[i], p_currency, l_vd[i]);
            END IF;
        END LOOP;
        l_fd := l_fd[1:l_nf];
        l_fk := l_fk[1:l_nf];
        l_fa := l_fa[1:l_nf];
        FOR i IN 1..l_nf LOOP
            IF l_fc[i] <> p_currency THEN
                l_fa[i] := convert_amount(l_fa[i], l_fc[i], p_currency, l_fd[i]);
            END IF;
        END LOOP;
        IF array_position(l_vv, NULL) IS NOT NULL OR array_position(l_fa, NULL) IS NOT NULL THEN
            l_issue := 'missing_rate';
        END IF;
    END IF;

    IF l_issue IS NULL THEN
        IF l_nv > 0 AND l_vd[1] = l_start THEN
            l_init := greatest(l_vv[1] - coalesce((
                SELECT sum(CASE WHEN f.k = 'deposit' THEN f.a ELSE -f.a END)
                FROM unnest(l_fd, l_fk, l_fa) AS f(d, k, a)
                WHERE f.d = l_start), 0), 0);
        END IF;

        IF l_closed IS NULL THEN
            l_end_value := l_vv[l_nv];
        ELSE
            l_end_value := 0;
            -- Closed without a final withdrawal: assume the remaining value is withdrawn.
            IF l_final IS NULL THEN
                l_rest := coalesce(l_vv[l_nv], 0) + coalesce((
                    SELECT sum(CASE WHEN f.k = 'deposit' THEN f.a ELSE -f.a END)
                    FROM unnest(l_fd, l_fk, l_fa) AS f(d, k, a)
                    WHERE l_nv = 0 OR f.d > l_vd[l_nv]), 0);
                IF l_rest > 0 AND l_nv = 0 THEN
                    l_issue := 'missing_withdrawal';
                ELSIF l_rest > 0 THEN
                    l_assumed := l_rest;
                END IF;
            END IF;
        END IF;
    END IF;

    IF l_issue IS NOT NULL THEN
        RETURN QUERY SELECT p_account_product_id, NULL::date, l_issue, NULL::numeric;
        RETURN;
    END IF;

    RETURN QUERY
        SELECT p_account_product_id, l_start, 'start'::text, l_init
        UNION ALL
        SELECT p_account_product_id, v.d, 'valuation', v.val
        FROM unnest(l_vd, l_vv) AS v(d, val)
        WHERE v.d > l_start AND v.d < l_end
        UNION ALL
        SELECT p_account_product_id, l_end, 'end', l_end_value
        UNION ALL
        SELECT p_account_product_id, l_end, 'artificial_withdrawal', l_assumed
        WHERE l_assumed IS NOT NULL
        UNION ALL
        SELECT p_account_product_id, f.d, f.k, f.a
        FROM unnest(l_fd, l_fk, l_fa) AS f(d, k, a);
END
$$;


-- ---------------------------------------------------------
-- Daily series of a set of events: value, flows, TWR index and drawdown.
-- ---------------------------------------------------------
CREATE FUNCTION calc_series(p_events holding_event[])
RETURNS TABLE (
    value_date    DATE,
    value         NUMERIC,
    initial_value NUMERIC,
    deposits      NUMERIC,
    withdrawals   NUMERIC,
    income        NUMERIC,
    is_valuation  BOOLEAN,
    twr           NUMERIC,
    drawdown      NUMERIC,
    twr_gaps      INT,
    gap_start     DATE)
LANGUAGE plpgsql STABLE AS $$
#variable_conflict use_column
DECLARE
    r        RECORD;
    l_first  BOOLEAN := TRUE;
    l_t      DATE;
    l_vprev  NUMERIC;
    l_cf     NUMERIC;
    l_s1     NUMERIC := 0;
    l_s2     NUMERIC := 0;
    l_den    NUMERIC;
    l_gain   NUMERIC;
    l_r      NUMERIC;
    l_growth NUMERIC := 1;
    l_peak   NUMERIC := 1;
    l_gaps   INT     := 0;
BEGIN
    initial_value := 0;
    deposits      := 0;
    withdrawals   := 0;
    income        := 0;

    FOR r IN
        WITH ev AS (
            SELECT e.holding_id, e.event_date AS d, e.kind, e.amount,
                   CASE e.kind WHEN 'start' THEN 1 WHEN 'valuation' THEN 2
                               WHEN 'end' THEN 3 ELSE 0 END AS ord,
                   CASE e.kind WHEN 'deposit'    THEN e.amount
                               WHEN 'withdrawal' THEN -e.amount
                               WHEN 'artificial_withdrawal' THEN -e.amount
                               WHEN 'income'     THEN -e.amount END AS flow
            FROM unnest(p_events) e
        ),
        anchored AS (
            SELECT ev.*,
                   CASE WHEN ev.kind = 'start' THEN ev.amount
                        ELSE ev.amount - coalesce(sum(ev.flow)
                             OVER (PARTITION BY ev.holding_id ORDER BY ev.d), 0)
                   END AS anchor
            FROM ev
        ),
        changes AS (
            SELECT a.d, a.kind, a.amount,
                   CASE WHEN a.ord = 0 THEN a.flow
                        ELSE a.anchor - lag(a.anchor, 1, 0::numeric)
                             OVER (PARTITION BY a.holding_id, a.ord = 0 ORDER BY a.d, a.ord)
                   END AS dv
            FROM anchored a
        )
        SELECT c.d,
               sum(sum(c.dv)) OVER (ORDER BY c.d)                              AS v,
               coalesce(sum(c.amount) FILTER (WHERE c.kind = 'start'), 0)      AS ent,
               coalesce(sum(c.amount) FILTER (WHERE c.kind = 'deposit'), 0)    AS dep,
               coalesce(sum(c.amount) FILTER (WHERE c.kind IN ('withdrawal', 'artificial_withdrawal')), 0) AS wd,
               coalesce(sum(c.amount) FILTER (WHERE c.kind = 'income'), 0)     AS inc,
               bool_or(c.kind IN ('start', 'valuation', 'end'))                AS pt
        FROM changes c
        GROUP BY c.d
        ORDER BY c.d
    LOOP
        initial_value := initial_value + r.ent;
        deposits      := deposits      + r.dep;
        withdrawals   := withdrawals   + r.wd;
        income        := income        + r.inc;
        gap_start     := NULL;

        IF l_first THEN
            l_first := FALSE;
            l_t     := r.d;
            l_vprev := r.v;
        ELSE
            l_cf := r.ent + r.dep - r.wd - r.inc;
            l_s1 := l_s1 + l_cf;
            l_s2 := l_s2 + l_cf * (r.d - l_t);

            IF r.pt THEN
                l_den  := l_vprev + l_s1 - l_s2 / (r.d - l_t);
                l_gain := r.v - l_vprev - l_s1;
                IF l_den > 0 THEN
                    IF l_growth IS NOT NULL THEN
                        l_r := l_gain / l_den;
                        l_growth := CASE WHEN 1 + l_r > 0 THEN round(l_growth * (1 + l_r), 20) END;
                        l_peak   := greatest(l_peak, l_growth);
                    END IF;
                ELSIF round(l_gain, 2) <> 0 THEN
                    l_gaps    := l_gaps + 1;
                    gap_start := l_t;
                END IF;
                l_t     := r.d;
                l_vprev := r.v;
                l_s1    := 0;
                l_s2    := 0;
            END IF;
        END IF;

        value_date   := r.d;
        value        := r.v;
        is_valuation := r.pt;
        twr          := l_growth - 1;
        drawdown     := CASE WHEN l_gaps = 0 THEN l_growth / l_peak - 1 END;
        twr_gaps     := l_gaps;
        RETURN NEXT;
    END LOOP;
END
$$;


-- ---------------------------------------------------------
-- Time series for BI.
-- ---------------------------------------------------------
CREATE FUNCTION calc_timeseries(p_events holding_event[])
RETURNS TABLE (
    value_date      DATE,
    value           NUMERIC,
    initial_value   NUMERIC,
    cum_deposits    NUMERIC,
    cum_withdrawals NUMERIC,
    cum_income      NUMERIC,
    net_invested    NUMERIC,
    gain            NUMERIC,
    twr             NUMERIC,
    drawdown        NUMERIC)
LANGUAGE sql STABLE AS $$
    SELECT s.value_date,
           round(s.value, 2),
           round(s.initial_value, 2),
           round(s.deposits, 2),
           round(s.withdrawals, 2),
           round(s.income, 2),
           round(s.initial_value + s.deposits - s.withdrawals, 2),
           round(s.value + s.withdrawals + s.income - s.initial_value - s.deposits, 2),
           CASE WHEN s.twr_gaps = 0 THEN round(s.twr, 10) END,
           round(s.drawdown, 10)
    FROM calc_series(p_events) s
    WHERE s.is_valuation
$$;


-- ---------------------------------------------------------
-- Returns for the whole period and for the last N years.
-- ---------------------------------------------------------
CREATE FUNCTION calc_returns(
    p_events holding_event[],
    p_years  INT[] DEFAULT '{1,3,5}')
RETURNS TABLE (
    period_years   INT,
    period_start   DATE,
    period_end     DATE,
    initial_value  NUMERIC,
    deposits       NUMERIC,
    withdrawals    NUMERIC,
    income         NUMERIC,
    end_value      NUMERIC,
    gain           NUMERIC,
    twr            NUMERIC,
    twr_annualized NUMERIC,
    xirr           NUMERIC,
    twr_gap        TEXT)
LANGUAGE plpgsql STABLE AS $$
#variable_conflict use_column
DECLARE
    l_d       DATE[];
    l_v       NUMERIC[];
    l_in      NUMERIC[];
    l_dep     NUMERIC[];
    l_wd      NUMERIC[];
    l_inc     NUMERIC[];
    l_twr     NUMERIC[];
    l_gaps    INT[];
    l_gs      DATE[];
    n         INT;
    l_y       INT;
    l_p       DATE;
    l_i0      INT;
    l_growth  NUMERIC;
    l_years   NUMERIC;
    l_cf      NUMERIC;
    l_x_dates DATE[];
    l_x_amts  NUMERIC[];
    l_u       DOUBLE PRECISION;
    k         INT;
BEGIN
    SELECT array_agg(s.value_date ORDER BY s.value_date), array_agg(s.value ORDER BY s.value_date),
           array_agg(s.initial_value ORDER BY s.value_date), array_agg(s.deposits ORDER BY s.value_date),
           array_agg(s.withdrawals ORDER BY s.value_date), array_agg(s.income ORDER BY s.value_date),
           array_agg(s.twr ORDER BY s.value_date), array_agg(s.twr_gaps ORDER BY s.value_date),
           array_agg(s.gap_start ORDER BY s.value_date)
    INTO l_d, l_v, l_in, l_dep, l_wd, l_inc, l_twr, l_gaps, l_gs
    FROM calc_series(p_events) s;

    n := coalesce(array_length(l_d, 1), 0);
    IF n = 0 THEN
        RETURN;
    END IF;

    FOREACH l_y IN ARRAY 0 || coalesce(p_years, '{}') LOOP
        CONTINUE WHEN l_y IS NULL OR l_y < 0;
        l_p := CASE WHEN l_y = 0 THEN l_d[1]
                    ELSE (l_d[n] - make_interval(years => l_y))::date END;
        CONTINUE WHEN l_p < l_d[1];

        l_i0 := 1;
        WHILE l_i0 < n AND l_d[l_i0 + 1] <= l_p LOOP
            l_i0 := l_i0 + 1;
        END LOOP;

        period_years := NULLIF(l_y, 0);
        period_start := l_p;
        period_end   := l_d[n];
        IF l_y = 0 THEN
            initial_value := round(l_in[n], 2);
            deposits      := round(l_dep[n], 2);
            withdrawals   := round(l_wd[n], 2);
            income        := round(l_inc[n], 2);
        ELSE
            initial_value := round(l_v[l_i0], 2);
            deposits      := round(l_dep[n] - l_dep[l_i0] + l_in[n] - l_in[l_i0], 2);
            withdrawals   := round(l_wd[n] - l_wd[l_i0], 2);
            income        := round(l_inc[n] - l_inc[l_i0], 2);
        END IF;
        end_value      := round(l_v[n], 2);
        gain           := end_value - initial_value - deposits + withdrawals + income;
        twr            := NULL;
        twr_annualized := NULL;
        xirr           := NULL;
        twr_gap        := NULL;

        IF l_d[n] > l_p THEN
            l_years := CASE WHEN l_y > 0 THEN l_y ELSE (l_d[n] - l_p) / 365.25 END;

            IF l_gaps[n] > l_gaps[l_i0] THEN
                SELECT string_agg(format('%s až %s', l_gs[g.i], l_d[g.i]), ', ' ORDER BY g.i)
                INTO twr_gap
                FROM generate_series(l_i0 + 1, n) AS g(i)
                WHERE l_gs[g.i] IS NOT NULL;
            END IF;

            l_growth := CASE WHEN twr_gap IS NULL THEN (1 + l_twr[n]) / (1 + l_twr[l_i0]) END;
            IF l_growth IS NOT NULL THEN
                twr := round(l_growth - 1, 10);
                IF l_years >= 1 THEN
                    twr_annualized := round(power(l_growth, 1 / l_years) - 1, 10);
                END IF;
            END IF;

            l_x_dates := ARRAY[l_p];
            l_x_amts  := ARRAY[-l_v[l_i0]];
            FOR k IN l_i0 + 1..n LOOP
                l_cf := (l_in[k] + l_dep[k] - l_wd[k] - l_inc[k])
                      - (l_in[k - 1] + l_dep[k - 1] - l_wd[k - 1] - l_inc[k - 1]);
                IF l_cf <> 0 THEN
                    l_x_dates := l_x_dates || l_d[k];
                    l_x_amts  := l_x_amts  || (-l_cf);
                END IF;
            END LOOP;
            l_u  := xirr_log_growth(l_x_dates || l_d[n], l_x_amts || l_v[n]);
            xirr := round((CASE WHEN l_u = '-Infinity' THEN -1
                                WHEN l_years < 1 THEN exp(l_u) - 1
                                ELSE exp(l_u / ((l_d[n] - l_p) / 365.0)) - 1
                           END)::numeric, 10);
        END IF;

        RETURN NEXT;
    END LOOP;
END
$$;


-- ---------------------------------------------------------
-- Returns as one row: whole period, 1, 3 and 5 years.
-- ---------------------------------------------------------
CREATE FUNCTION calc_returns_wide(p_events holding_event[])
RETURNS SETOF return_metrics
LANGUAGE sql STABLE AS $$
    SELECT
        max(r.period_start)   FILTER (WHERE r.period_years IS NULL),
        max(r.period_end)     FILTER (WHERE r.period_years IS NULL),
        max(r.initial_value)  FILTER (WHERE r.period_years IS NULL),
        max(r.deposits)       FILTER (WHERE r.period_years IS NULL),
        max(r.withdrawals)    FILTER (WHERE r.period_years IS NULL),
        max(r.income)         FILTER (WHERE r.period_years IS NULL),
        max(r.end_value)      FILTER (WHERE r.period_years IS NULL),
        max(r.xirr)           FILTER (WHERE r.period_years IS NULL),
        max(r.twr)            FILTER (WHERE r.period_years IS NULL),
        max(r.twr_annualized) FILTER (WHERE r.period_years IS NULL),

        max(r.initial_value)              FILTER (WHERE r.period_years = 1),
        max(r.deposits - r.withdrawals)   FILTER (WHERE r.period_years = 1),
        max(r.income)                     FILTER (WHERE r.period_years = 1),
        max(r.gain)                       FILTER (WHERE r.period_years = 1),
        max(r.twr)                        FILTER (WHERE r.period_years = 1),
        max(r.xirr)                       FILTER (WHERE r.period_years = 1),

        max(r.initial_value)              FILTER (WHERE r.period_years = 3),
        max(r.deposits - r.withdrawals)   FILTER (WHERE r.period_years = 3),
        max(r.income)                     FILTER (WHERE r.period_years = 3),
        max(r.gain)                       FILTER (WHERE r.period_years = 3),
        max(r.twr)                        FILTER (WHERE r.period_years = 3),
        max(r.twr_annualized)             FILTER (WHERE r.period_years = 3),
        max(r.xirr)                       FILTER (WHERE r.period_years = 3),

        max(r.initial_value)              FILTER (WHERE r.period_years = 5),
        max(r.deposits - r.withdrawals)   FILTER (WHERE r.period_years = 5),
        max(r.income)                     FILTER (WHERE r.period_years = 5),
        max(r.gain)                       FILTER (WHERE r.period_years = 5),
        max(r.twr)                        FILTER (WHERE r.period_years = 5),
        max(r.twr_annualized)             FILTER (WHERE r.period_years = 5),
        max(r.xirr)                       FILTER (WHERE r.period_years = 5),

        CASE WHEN bool_or(r.twr_gap IS NOT NULL) THEN
            format('úseky bez vyhodnocení: %s; TWR chybí za období: %s',
                   max(r.twr_gap) FILTER (WHERE r.period_years IS NULL),
                   concat_ws(', ', 'celé',
                       CASE WHEN bool_or(r.twr_gap IS NOT NULL AND r.period_years = 1) THEN '1 rok' END,
                       CASE WHEN bool_or(r.twr_gap IS NOT NULL AND r.period_years = 3) THEN '3 roky' END,
                       CASE WHEN bool_or(r.twr_gap IS NOT NULL AND r.period_years = 5) THEN '5 let' END))
        END
    FROM calc_returns(p_events, '{1,3,5}'::int[]) r
    HAVING count(*) > 0
$$;


-- ---------------------------------------------------------
-- Metrics of one holding.
-- ---------------------------------------------------------
CREATE FUNCTION calc_account_product_metrics(
    p_account_product_id BIGINT,
    p_as_of              DATE,
    p_currency           CHAR(3))
RETURNS SETOF return_metrics
LANGUAGE sql STABLE AS $$
    SELECT * FROM calc_returns_wide(ARRAY(
        SELECT e FROM account_product_events(p_account_product_id, p_as_of, p_currency) e
        WHERE e.event_date IS NOT NULL))
$$;


-- ---------------------------------------------------------
-- Checks run before every recalculation.
-- ---------------------------------------------------------
CREATE OR REPLACE FUNCTION assert_refresh_allowed() RETURNS void
LANGUAGE plpgsql STABLE SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    l_owner OID;
    l_found TEXT;
BEGIN
    SELECT c.relowner INTO l_owner
    FROM pg_catalog.pg_class c
    WHERE c.oid = 'public.rpt_portfolio_products'::pg_catalog.regclass;

    IF NOT pg_catalog.pg_has_role(current_user, l_owner, 'USAGE') THEN
        RAISE EXCEPTION 'Přepočet smí spouštět jen správce databáze.' USING ERRCODE = '42501';
    END IF;

    SELECT pg_catalog.string_agg(x.name, ', ') INTO l_found
    FROM (
        SELECT p.oid::pg_catalog.regprocedure::pg_catalog.text || ' (' || r.rolname || ')' AS name
        FROM pg_catalog.pg_proc p
        JOIN pg_catalog.pg_roles r ON r.oid = p.proowner
        WHERE p.pronamespace = 'public'::pg_catalog.regnamespace
          AND NOT r.rolsuper AND NOT pg_catalog.pg_has_role(p.proowner, l_owner, 'USAGE')
        UNION ALL
        SELECT o.oid::pg_catalog.regoperator::pg_catalog.text || ' (' || r.rolname || ')'
        FROM pg_catalog.pg_operator o
        JOIN pg_catalog.pg_roles r ON r.oid = o.oprowner
        WHERE o.oprnamespace = 'public'::pg_catalog.regnamespace
          AND NOT r.rolsuper AND NOT pg_catalog.pg_has_role(o.oprowner, l_owner, 'USAGE')
    ) x;
    IF l_found IS NOT NULL THEN
        RAISE EXCEPTION 'Ve schématu public jsou funkce nebo operátory cizí role: %', l_found
            USING ERRCODE = '42501',
                  HINT = 'Odstraňte je a dané roli odeberte právo CREATE ve schématu public.';
    END IF;
END
$$;


-- ---------------------------------------------------------
-- Currencies and dates for the asset, liability and net worth outputs.
-- ---------------------------------------------------------
CREATE OR REPLACE FUNCTION report_runs()
RETURNS TABLE (currency_code CHAR(3), as_of_date DATE)
LANGUAGE sql STABLE AS $$
    SELECT m.currency_code, max(m.as_of_date)
    FROM account_product_metrics m
    GROUP BY m.currency_code
    UNION ALL
    SELECT 'CZK'::char(3), CURRENT_DATE
    WHERE NOT EXISTS (SELECT 1 FROM account_product_metrics m WHERE m.currency_code = 'CZK')
$$;


-- ---------------------------------------------------------
-- Split of holdings into regions, currencies, classes and subclasses.
-- ---------------------------------------------------------
DROP FUNCTION IF EXISTS holding_allocation(BIGINT[]);
CREATE FUNCTION holding_allocation(p_client_ids BIGINT[] DEFAULT NULL)
RETURNS TABLE (advisor_id BIGINT, client_id BIGINT, account_product_id BIGINT,
               product_id BIGINT, as_of_date DATE, dimension TEXT, item_code TEXT,
               item_name TEXT, parent_code TEXT, sort_order INT, share NUMERIC,
               value_czk NUMERIC)
LANGUAGE sql STABLE
SET search_path = pg_catalog, pg_temp AS $$
    WITH base AS (
        SELECT r.advisor_id, r.client_id, r.account_product_id, r.product_id,
               r.as_of_date, coalesce(r.end_value, 0) AS end_value
        FROM public.rpt_portfolio_products r
        WHERE r.currency_code = 'CZK'
          AND (p_client_ids IS NULL OR r.client_id = ANY (p_client_ids))
    ),
    dims (dimension) AS (
        VALUES ('region'), ('currency'), ('class'), ('subclass')
    ),
    w AS (
        SELECT 'region' AS dimension, x.product_id, x.as_of_date,
               g.code::text AS item_code, g.name AS item_name, NULL::text AS parent_code,
               g.sort_order, x.weight
        FROM public.product_region_weights x
        JOIN public.regions g ON g.id = x.region_id
        UNION ALL
        SELECT 'currency', x.product_id, x.as_of_date,
               cu.code::text, cu.name, NULL, NULL, x.weight
        FROM public.product_currency_weights x
        JOIN public.currencies cu ON cu.code = x.currency_code
        UNION ALL
        SELECT 'class', x.product_id, x.as_of_date,
               k.code::text, k.name, NULL, k.sort_order, x.weight
        FROM public.product_subclass_weights x
        JOIN public.product_subclasses s ON s.id = x.product_subclass_id
        JOIN public.product_classes    k ON k.id = s.product_class_id
        UNION ALL
        SELECT 'subclass', x.product_id, x.as_of_date,
               s.code, k.name || ' – ' || s.name, k.code::text,
               k.sort_order * 100 + s.sort_order, x.weight
        FROM public.product_subclass_weights x
        JOIN public.product_subclasses s ON s.id = x.product_subclass_id
        JOIN public.product_classes    k ON k.id = s.product_class_id
    ),
    snap AS (
        SELECT b.*, d.dimension,
               (SELECT max(w.as_of_date) FROM w
                WHERE w.product_id = b.product_id
                  AND w.dimension  = d.dimension
                  AND w.as_of_date <= b.as_of_date) AS weight_date
        FROM base b
        CROSS JOIN dims d
    ),
    picked AS (
        SELECT s.advisor_id, s.client_id, s.account_product_id, s.product_id,
               s.as_of_date, s.end_value, s.dimension,
               w.item_code, w.item_name, w.parent_code, w.sort_order, w.weight,
               sum(w.weight) OVER (PARTITION BY s.client_id, s.account_product_id,
                                                s.dimension) AS weight_sum
        FROM snap s
        JOIN w ON w.product_id = s.product_id
              AND w.dimension  = s.dimension
              AND w.as_of_date = s.weight_date
    ),
    parts AS (
        SELECT advisor_id, client_id, account_product_id, product_id, as_of_date, end_value,
               dimension, item_code, item_name, parent_code, sort_order,
               weight / CASE WHEN weight_sum >= 0.99 THEN weight_sum ELSE 1 END AS share
        FROM picked
        UNION ALL
        -- Unclassified remainder
        SELECT s.advisor_id, s.client_id, s.account_product_id, s.product_id, s.as_of_date,
               s.end_value, s.dimension, 'unclassified', 'Nezařazeno', NULL, 9999,
               CASE WHEN coalesce(t.weight_sum, 0) >= 0.99 THEN 0
                    ELSE 1 - coalesce(t.weight_sum, 0) END
        FROM snap s
        LEFT JOIN (SELECT DISTINCT client_id, account_product_id, dimension, weight_sum
                   FROM picked) t
               ON t.client_id          = s.client_id
              AND t.account_product_id = s.account_product_id
              AND t.dimension          = s.dimension
    )
    SELECT advisor_id, client_id, account_product_id, product_id, as_of_date,
           dimension, item_code, item_name, parent_code, sort_order, share,
           end_value * share
    FROM parts
    WHERE share <> 0
$$;


-- ---------------------------------------------------------
-- Rebuild of the BI outputs.
-- ---------------------------------------------------------
CREATE OR REPLACE PROCEDURE refresh_reports(p_client_ids BIGINT[] DEFAULT NULL)
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM public.assert_refresh_allowed();

    LOCK TABLE public.rpt_portfolio_products IN SHARE ROW EXCLUSIVE MODE;

    DELETE FROM rpt_portfolio_products   WHERE p_client_ids IS NULL OR client_id = ANY (p_client_ids);
    DELETE FROM rpt_portfolio_summary    WHERE p_client_ids IS NULL OR client_id = ANY (p_client_ids);
    DELETE FROM rpt_product_timeseries   WHERE p_client_ids IS NULL OR client_id = ANY (p_client_ids);
    DELETE FROM rpt_portfolio_timeseries WHERE p_client_ids IS NULL OR client_id = ANY (p_client_ids);
    DELETE FROM rpt_client_allocation    WHERE p_client_ids IS NULL OR client_id = ANY (p_client_ids);
    DELETE FROM rpt_calc_issues          WHERE p_client_ids IS NULL OR client_id = ANY (p_client_ids);
    DELETE FROM rpt_client_assets        WHERE p_client_ids IS NULL OR client_id = ANY (p_client_ids);
    DELETE FROM rpt_client_liabilities   WHERE p_client_ids IS NULL OR client_id = ANY (p_client_ids);
    DELETE FROM rpt_client_net_worth     WHERE p_client_ids IS NULL OR client_id = ANY (p_client_ids);

    -- Products
    INSERT INTO rpt_portfolio_products (
        advisor_id, client_id, client_name, account_id, account_name, bucket_name,
        account_product_id, product_id, product_title, isin,
        currency_code, as_of_date, start_date, end_value_date, holding_years, ownership_share,
        initial_value, deposits, withdrawals, net_deposits, income, end_value, total_gain,
        portfolio_weight, money_multiple, xirr, twr, twr_annualized,
        initial_value_1y, net_deposits_1y, income_1y, gain_1y, twr_1y, xirr_1y,
        initial_value_3y, net_deposits_3y, income_3y, gain_3y, twr_3y, twr_3y_annualized, xirr_3y,
        initial_value_5y, net_deposits_5y, income_5y, gain_5y, twr_5y, twr_5y_annualized, xirr_5y,
        twr_gap)
    WITH latest AS (
        SELECT DISTINCT ON (m.account_product_id, m.currency_code) m.*
        FROM account_product_metrics m
        ORDER BY m.account_product_id, m.currency_code, m.as_of_date DESC
    )
    SELECT
        c.advisor_id,
        c.id,
        c.first_name || ' ' || c.last_name,
        a.id,
        a.name,
        b.name,
        ap.id,
        p.id,
        p.title,
        p.isin,
        l.currency_code,
        l.as_of_date,
        l.start_date,
        l.end_value_date,
        l.holding_years,
        ao.ownership_share,
        l.initial_value * ao.ownership_share,
        l.deposits      * ao.ownership_share,
        l.withdrawals   * ao.ownership_share,
        l.net_deposits  * ao.ownership_share,
        l.income        * ao.ownership_share,
        l.end_value     * ao.ownership_share,
        l.total_gain    * ao.ownership_share,
        l.end_value * ao.ownership_share
            / NULLIF(SUM(l.end_value * ao.ownership_share)
                     OVER (PARTITION BY c.id, l.currency_code), 0),
        l.money_multiple,
        l.xirr,
        l.twr,
        l.twr_annualized,
        l.initial_value_1y * ao.ownership_share, l.net_deposits_1y * ao.ownership_share,
        l.income_1y * ao.ownership_share, l.gain_1y * ao.ownership_share,
        l.twr_1y, l.xirr_1y,
        l.initial_value_3y * ao.ownership_share, l.net_deposits_3y * ao.ownership_share,
        l.income_3y * ao.ownership_share, l.gain_3y * ao.ownership_share,
        l.twr_3y, l.twr_3y_annualized, l.xirr_3y,
        l.initial_value_5y * ao.ownership_share, l.net_deposits_5y * ao.ownership_share,
        l.income_5y * ao.ownership_share, l.gain_5y * ao.ownership_share,
        l.twr_5y, l.twr_5y_annualized, l.xirr_5y,
        l.twr_gap
    FROM latest l
    JOIN account_products  ap ON ap.id = l.account_product_id
    JOIN accounts          a  ON a.id  = ap.account_id
    JOIN account_ownership ao ON ao.account_id = a.id
    JOIN clients           c  ON c.id  = ao.client_id
    JOIN products          p  ON p.id  = ap.product_id
    LEFT JOIN buckets      b  ON b.id  = ap.bucket_id
    WHERE ap.is_in_portfolio
      AND c.is_active
      AND (p_client_ids IS NULL OR c.id = ANY (p_client_ids));

    -- Time series and portfolio summary
    WITH holdings AS (
        SELECT r.advisor_id, r.client_id, r.client_name, r.account_name, r.product_title,
               r.currency_code, r.account_product_id,
               ARRAY(SELECT (e.holding_id, e.event_date, e.kind,
                             e.amount * r.ownership_share)::holding_event
                     FROM account_product_events(
                         r.account_product_id, r.as_of_date, r.currency_code) e
                     WHERE e.event_date IS NOT NULL) AS events
        FROM rpt_portfolio_products r
        WHERE p_client_ids IS NULL OR r.client_id = ANY (p_client_ids)
    ),
    portfolios AS (
        SELECT h.advisor_id, h.client_id, h.client_name, h.currency_code, array_agg(e) AS events
        FROM holdings h
        CROSS JOIN LATERAL unnest(h.events) e
        GROUP BY h.advisor_id, h.client_id, h.client_name, h.currency_code
    ),
    product_series AS (
        INSERT INTO rpt_product_timeseries (
            advisor_id, client_id, client_name, account_name, product_title,
            account_product_id, currency_code, value_date,
            value, initial_value, cum_deposits, cum_withdrawals, cum_income,
            net_invested, gain, twr, drawdown)
        SELECT h.advisor_id, h.client_id, h.client_name, h.account_name, h.product_title,
               h.account_product_id, h.currency_code, s.*
        FROM holdings h
        CROSS JOIN LATERAL calc_timeseries(h.events) s
        RETURNING 1
    ),
    portfolio_series AS (
        INSERT INTO rpt_portfolio_timeseries (
            advisor_id, client_id, client_name, currency_code, value_date,
            value, initial_value, cum_deposits, cum_withdrawals, cum_income,
            net_invested, gain, twr, drawdown)
        SELECT p.advisor_id, p.client_id, p.client_name, p.currency_code, s.*
        FROM portfolios p
        CROSS JOIN LATERAL calc_timeseries(p.events) s
        RETURNING 1
    ),
    agg AS (
        SELECT
            r.advisor_id,
            r.client_id,
            r.client_name,
            r.currency_code,
            max(r.as_of_date)                                   AS as_of_date,
            min(r.start_date)                                   AS start_date,
            max(r.end_value_date)                               AS end_value_date,
            min(r.end_value_date) FILTER (WHERE NOT s.closed)   AS oldest_end_value_date,
            count(DISTINCT r.account_id)                        AS account_count,
            count(*)                                            AS product_count,
            count(*) FILTER (WHERE NOT s.closed)                AS active_product_count,
            sum(r.initial_value)                                AS initial_value,
            sum(r.deposits)                                     AS deposits,
            sum(r.withdrawals)                                  AS withdrawals,
            sum(r.net_deposits)                                 AS net_deposits,
            sum(r.income)                                       AS income,
            sum(r.end_value)                                    AS end_value,
            sum(r.total_gain)                                   AS total_gain
        FROM rpt_portfolio_products r
        JOIN account_products ap ON ap.id = r.account_product_id
        CROSS JOIN LATERAL (
            SELECT ap.end_date IS NOT NULL AND ap.end_date <= r.as_of_date AS closed
        ) s
        WHERE p_client_ids IS NULL OR r.client_id = ANY (p_client_ids)
        GROUP BY r.advisor_id, r.client_id, r.client_name, r.currency_code
    )
    INSERT INTO rpt_portfolio_summary (
        advisor_id, client_id, client_name, currency_code, as_of_date,
        start_date, end_value_date, oldest_end_value_date, holding_years,
        account_count, product_count, active_product_count,
        initial_value, deposits, withdrawals, net_deposits, income, end_value, total_gain,
        money_multiple, xirr, twr, twr_annualized,
        initial_value_1y, net_deposits_1y, income_1y, gain_1y, twr_1y, xirr_1y,
        initial_value_3y, net_deposits_3y, income_3y, gain_3y, twr_3y, twr_3y_annualized, xirr_3y,
        initial_value_5y, net_deposits_5y, income_5y, gain_5y, twr_5y, twr_5y_annualized, xirr_5y,
        twr_gap)
    SELECT
        a.advisor_id, a.client_id, a.client_name, a.currency_code, a.as_of_date,
        a.start_date, a.end_value_date, a.oldest_end_value_date,
        (a.end_value_date - a.start_date) / 365.25,
        a.account_count, a.product_count, a.active_product_count,
        a.initial_value, a.deposits, a.withdrawals, a.net_deposits, a.income,
        a.end_value, a.total_gain,
        (a.end_value + a.withdrawals + a.income) / NULLIF(a.initial_value + a.deposits, 0),
        t.xirr, t.twr, t.twr_annualized,
        t.initial_value_1y, t.net_deposits_1y, t.income_1y, t.gain_1y, t.twr_1y, t.xirr_1y,
        t.initial_value_3y, t.net_deposits_3y, t.income_3y, t.gain_3y,
        t.twr_3y, t.twr_3y_annualized, t.xirr_3y,
        t.initial_value_5y, t.net_deposits_5y, t.income_5y, t.gain_5y,
        t.twr_5y, t.twr_5y_annualized, t.xirr_5y,
        t.twr_gap
    FROM agg a
    LEFT JOIN portfolios p ON p.client_id = a.client_id AND p.currency_code = a.currency_code
    LEFT JOIN LATERAL calc_returns_wide(p.events) t ON TRUE;

    -- Allocation and its returns
    INSERT INTO rpt_client_allocation (
        advisor_id, client_id, client_name, dimension, item_code, item_name, parent_code, sort_order,
        value_czk, weight, as_of_date,
        start_date, initial_value, deposits, withdrawals, net_deposits, income, total_gain,
        money_multiple, xirr, twr, twr_annualized,
        initial_value_1y, net_deposits_1y, income_1y, gain_1y, twr_1y, xirr_1y,
        initial_value_3y, net_deposits_3y, income_3y, gain_3y, twr_3y, twr_3y_annualized, xirr_3y,
        initial_value_5y, net_deposits_5y, income_5y, gain_5y, twr_5y, twr_5y_annualized, xirr_5y,
        twr_gap)
    WITH parts AS (
        SELECT a.*, r.client_name, r.start_date, r.initial_value, r.deposits, r.withdrawals,
               r.net_deposits, r.income, r.total_gain
        FROM public.holding_allocation(p_client_ids) a
        JOIN rpt_portfolio_products r
          ON r.client_id = a.client_id
         AND r.account_product_id = a.account_product_id
         AND r.currency_code = 'CZK'
    ),
    holdings AS (
        SELECT r.client_id, r.account_product_id,
               ARRAY(SELECT (e.holding_id, e.event_date, e.kind,
                             e.amount * r.ownership_share)::holding_event
                     FROM account_product_events(
                         r.account_product_id, r.as_of_date, r.currency_code) e
                     WHERE e.event_date IS NOT NULL) AS events
        FROM rpt_portfolio_products r
        WHERE r.currency_code = 'CZK'
          AND (p_client_ids IS NULL OR r.client_id = ANY (p_client_ids))
    ),
    ends AS (
        SELECT r.client_id, max(r.end_value_date) AS end_date
        FROM rpt_portfolio_products r
        WHERE r.currency_code = 'CZK'
          AND (p_client_ids IS NULL OR r.client_id = ANY (p_client_ids))
        GROUP BY r.client_id
    ),
    items AS (
        SELECT advisor_id, client_id, client_name, dimension, item_code,
               min(item_name) AS item_name, min(parent_code) AS parent_code,
               min(sort_order) AS sort_order, max(as_of_date) AS as_of_date,
               sum(value_czk) AS value_czk, min(start_date) AS start_date,
               sum(initial_value * share) AS initial_value,
               sum(deposits      * share) AS deposits,
               sum(withdrawals   * share) AS withdrawals,
               sum(net_deposits  * share) AS net_deposits,
               sum(income        * share) AS income,
               sum(total_gain    * share) AS total_gain
        FROM parts
        GROUP BY advisor_id, client_id, client_name, dimension, item_code
    ),
    item_events AS (
        SELECT p.client_id, p.dimension, p.item_code,
               array_agg((e.holding_id, e.event_date, e.kind, e.amount * p.share)::holding_event)
                   || ARRAY[(0, min(n.end_date), 'valuation', 0)::holding_event] AS events
        FROM parts p
        JOIN holdings h ON h.client_id = p.client_id AND h.account_product_id = p.account_product_id
        JOIN ends n ON n.client_id = p.client_id
        CROSS JOIN LATERAL unnest(h.events) e
        GROUP BY p.client_id, p.dimension, p.item_code
    )
    SELECT
        i.advisor_id, i.client_id, i.client_name, i.dimension, i.item_code, i.item_name,
        i.parent_code, i.sort_order, i.value_czk,
        i.value_czk / NULLIF(sum(i.value_czk) OVER (PARTITION BY i.client_id, i.dimension), 0),
        i.as_of_date,
        i.start_date, i.initial_value, i.deposits, i.withdrawals, i.net_deposits, i.income,
        i.total_gain,
        (i.value_czk + i.withdrawals + i.income) / NULLIF(i.initial_value + i.deposits, 0),
        t.xirr, t.twr, t.twr_annualized,
        t.initial_value_1y, t.net_deposits_1y, t.income_1y, t.gain_1y, t.twr_1y, t.xirr_1y,
        t.initial_value_3y, t.net_deposits_3y, t.income_3y, t.gain_3y,
        t.twr_3y, t.twr_3y_annualized, t.xirr_3y,
        t.initial_value_5y, t.net_deposits_5y, t.income_5y, t.gain_5y,
        t.twr_5y, t.twr_5y_annualized, t.xirr_5y,
        t.twr_gap
    FROM items i
    LEFT JOIN item_events v
           ON v.client_id = i.client_id AND v.dimension = i.dimension AND v.item_code = i.item_code
    LEFT JOIN LATERAL calc_returns_wide(v.events) t ON TRUE;

    -- Holding issues
    INSERT INTO rpt_calc_issues (
        advisor_id, client_id, client_name, account_id, account_name,
        account_product_id, product_id, product_title, currency_code, as_of_date,
        severity, issue, detail)
    SELECT c.advisor_id, c.id, c.first_name || ' ' || c.last_name, a.id, a.name,
           ap.id, p.id, p.title, i.currency_code, i.as_of_date,
           i.severity, i.issue, i.detail
    FROM account_product_issues i
    JOIN account_products  ap ON ap.id = i.account_product_id
    JOIN accounts          a  ON a.id  = ap.account_id
    JOIN account_ownership ao ON ao.account_id = a.id
    JOIN clients           c  ON c.id  = ao.client_id
    JOIN products          p  ON p.id  = ap.product_id
    WHERE ap.is_in_portfolio
      AND c.is_active
      AND (p_client_ids IS NULL OR c.id = ANY (p_client_ids));

    -- Other assets
    INSERT INTO rpt_client_assets (
        advisor_id, client_id, client_name, asset_id, currency_code, as_of_date, title,
        asset_class_name, asset_subclass_name, is_investment, ownership_share,
        value, value_date, value_source)
    SELECT c.advisor_id, c.id, c.first_name || ' ' || c.last_name, s.id, r.currency_code,
           r.as_of_date, s.title,
           ac.name, sc.name, sc.is_investment, o.ownership_share,
           round(convert_amount(x.amount, x.currency_code, r.currency_code, x.value_date)
                 * o.ownership_share, 2),
           x.value_date, x.value_source
    FROM report_runs() r
    CROSS JOIN assets s
    JOIN asset_ownership  o  ON o.asset_id = s.id
    JOIN clients          c  ON c.id  = o.client_id
    JOIN asset_subclasses sc ON sc.id = s.asset_subclass_id
    JOIN asset_classes    ac ON ac.id = sc.asset_class_id
    CROSS JOIN LATERAL (
        SELECT y.amount, y.currency_code, y.value_date, y.value_source
        FROM (
            (SELECT v.value AS amount, v.currency_code, v.valuation_date AS value_date,
                    'valuation'::text AS value_source, 1 AS priority
             FROM asset_valuations v
             WHERE v.asset_id = s.id AND v.valuation_date <= r.as_of_date
             ORDER BY v.valuation_date DESC
             LIMIT 1)
            UNION ALL
            SELECT s.purchase_value, s.currency_code, coalesce(s.purchase_date, r.as_of_date),
                   'purchase', 2
            WHERE s.purchase_date IS NULL OR s.purchase_date <= r.as_of_date
        ) y
        ORDER BY y.priority
        LIMIT 1
    ) x
    WHERE c.is_active
      AND (p_client_ids IS NULL OR c.id = ANY (p_client_ids));

    -- Liabilities
    INSERT INTO rpt_client_liabilities (
        advisor_id, client_id, client_name, liability_id, currency_code, as_of_date, title,
        liability_type_name, ownership_share, balance, balance_date, balance_source)
    SELECT c.advisor_id, c.id, c.first_name || ' ' || c.last_name, l.id, r.currency_code,
           r.as_of_date, l.title,
           lt.name, o.ownership_share,
           round(convert_amount(x.amount, l.currency_code, r.currency_code, x.balance_date)
                 * o.ownership_share, 2),
           x.balance_date, x.balance_source
    FROM report_runs() r
    CROSS JOIN liabilities l
    JOIN liability_ownership o  ON o.liability_id = l.id
    JOIN clients             c  ON c.id  = o.client_id
    JOIN liability_types     lt ON lt.id = l.liability_type_id
    CROSS JOIN LATERAL (
        SELECT y.amount, y.balance_date, y.balance_source
        FROM (
            (SELECT b.balance AS amount, b.balance_date,
                    'balance'::text AS balance_source, 1 AS priority
             FROM liability_balances b
             WHERE b.liability_id = l.id AND b.balance_date <= r.as_of_date
             ORDER BY b.balance_date DESC
             LIMIT 1)
            UNION ALL
            SELECT l.principal_amount, coalesce(l.start_date, r.as_of_date), 'principal', 2
            WHERE l.start_date IS NULL OR l.start_date <= r.as_of_date
        ) y
        ORDER BY y.priority
        LIMIT 1
    ) x
    WHERE c.is_active
      AND (p_client_ids IS NULL OR c.id = ANY (p_client_ids));

    -- Net worth
    INSERT INTO rpt_client_net_worth (
        advisor_id, client_id, client_name, currency_code, as_of_date,
        investments_value, assets_value, liabilities_value, net_worth,
        asset_count, liability_count, unconverted_count)
    SELECT c.advisor_id, c.id, c.first_name || ' ' || c.last_name, r.currency_code, r.as_of_date,
           t.investments, t.assets, t.liabilities,
           t.investments + t.assets - t.liabilities,
           t.asset_count, t.liability_count, t.unconverted
    FROM report_runs() r
    CROSS JOIN clients c
    CROSS JOIN LATERAL (
        SELECT
            coalesce((SELECT round(sum(p.end_value), 2) FROM rpt_portfolio_products p
                      WHERE p.client_id = c.id AND p.currency_code = r.currency_code), 0) AS investments,
            EXISTS (SELECT 1 FROM rpt_portfolio_products p
                    WHERE p.client_id = c.id AND p.currency_code = r.currency_code)       AS has_investments,
            coalesce(a.total, 0)                               AS assets,
            coalesce(a.items, 0)::int                          AS asset_count,
            coalesce(b.total, 0)                               AS liabilities,
            coalesce(b.items, 0)::int                          AS liability_count,
            (coalesce(a.missing, 0) + coalesce(b.missing, 0))::int AS unconverted
        FROM (SELECT sum(x.value) AS total, count(*) AS items,
                     count(*) FILTER (WHERE x.value IS NULL) AS missing
              FROM rpt_client_assets x
              WHERE x.client_id = c.id AND x.currency_code = r.currency_code) a
        CROSS JOIN (SELECT sum(x.balance) AS total, count(*) AS items,
                           count(*) FILTER (WHERE x.balance IS NULL) AS missing
                    FROM rpt_client_liabilities x
                    WHERE x.client_id = c.id AND x.currency_code = r.currency_code) b
    ) t
    WHERE c.is_active
      AND (p_client_ids IS NULL OR c.id = ANY (p_client_ids))
      AND (t.has_investments OR t.asset_count > 0 OR t.liability_count > 0);
END
$$;


-- ---------------------------------------------------------
-- Recalculation of holding metrics and outputs.
-- ---------------------------------------------------------
CREATE OR REPLACE PROCEDURE refresh_metrics(
    p_as_of      DATE    DEFAULT CURRENT_DATE,
    p_currency   CHAR(3) DEFAULT 'CZK',
    p_advisor_id BIGINT  DEFAULT NULL)
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    l_rows    INT;
    l_skipped INT;
    l_clients BIGINT[];
BEGIN
    PERFORM public.assert_refresh_allowed();

    LOCK TABLE public.rpt_portfolio_products IN SHARE ROW EXCLUSIVE MODE;

    DELETE FROM account_product_metrics
    WHERE as_of_date = p_as_of
      AND currency_code = p_currency
      AND (p_advisor_id IS NULL OR advisor_id = p_advisor_id);

    INSERT INTO account_product_metrics (
        account_product_id, advisor_id, as_of_date, currency_code,
        start_date, end_value_date, initial_value, deposits, withdrawals, income, end_value,
        xirr, twr, twr_annualized,
        initial_value_1y, net_deposits_1y, income_1y, gain_1y, twr_1y, xirr_1y,
        initial_value_3y, net_deposits_3y, income_3y, gain_3y, twr_3y, twr_3y_annualized, xirr_3y,
        initial_value_5y, net_deposits_5y, income_5y, gain_5y, twr_5y, twr_5y_annualized, xirr_5y,
        twr_gap)
    SELECT ap.id, a.advisor_id, p_as_of, p_currency, m.*
    FROM account_products ap
    JOIN accounts a ON a.id = ap.account_id
    CROSS JOIN LATERAL calc_account_product_metrics(ap.id, p_as_of, p_currency) m
    WHERE p_advisor_id IS NULL OR a.advisor_id = p_advisor_id;

    GET DIAGNOSTICS l_rows = ROW_COUNT;

    -- Holding issues
    DELETE FROM account_product_issues
    WHERE currency_code = p_currency
      AND (p_advisor_id IS NULL OR advisor_id = p_advisor_id);

    INSERT INTO account_product_issues (advisor_id, account_product_id, currency_code, as_of_date, issue, detail)
    WITH holdings AS (
        SELECT ap.*, a.advisor_id,
               EXISTS (SELECT 1 FROM account_product_metrics m
                       WHERE m.account_product_id = ap.id
                         AND m.as_of_date = p_as_of
                         AND m.currency_code = p_currency) AS calculated
        FROM account_products ap
        JOIN accounts a ON a.id = ap.account_id
        WHERE p_advisor_id IS NULL OR a.advisor_id = p_advisor_id
    ),
    flows AS (
        SELECT f.account_product_id, f.flow_date, ft.direction
        FROM account_product_flows f
        JOIN flow_types ft ON ft.id = f.flow_type_id
        WHERE f.flow_date <= p_as_of AND ft.direction <> 'none'
    )
    SELECT h.advisor_id, h.id, p_currency, p_as_of,
           coalesce((SELECT e.kind FROM account_product_events(h.id, p_as_of, p_currency) e
                     WHERE e.event_date IS NULL), 'not_calculable'),
           NULL
    FROM holdings h
    WHERE NOT h.calculated
    UNION ALL
    SELECT h.advisor_id, h.id, p_currency, p_as_of, 'artificial_withdrawal',
           format('chybí závěrečný výběr, dosazen výběr zbývající hodnoty %s %s k %s (celá držba)',
                  round(e.amount, 2), p_currency, e.event_date)
    FROM holdings h
    CROSS JOIN LATERAL account_product_events(h.id, p_as_of, p_currency) e
    WHERE h.calculated AND h.end_date <= p_as_of AND e.kind = 'artificial_withdrawal'
    UNION ALL
    SELECT h.advisor_id, h.id, p_currency, p_as_of, 'flows_before_takeover',
           format('toky před převzetím %s: %s', h.takeover_date, count(*))
    FROM holdings h
    JOIN flows f ON f.account_product_id = h.id AND f.flow_date < h.takeover_date
    WHERE h.calculated AND h.takeover_value IS NOT NULL AND h.takeover_date <= p_as_of
    GROUP BY h.advisor_id, h.id, h.takeover_date
    UNION ALL
    SELECT h.advisor_id, h.id, p_currency, p_as_of, 'income_on_accumulating',
           format('výnosy u akumulačního produktu: %s', count(*))
    FROM holdings h
    JOIN products p ON p.id = h.product_id AND p.distribution_frequency = 0
    JOIN flows f ON f.account_product_id = h.id AND f.direction = 'income'
    WHERE h.calculated
    GROUP BY h.advisor_id, h.id
    UNION ALL
    SELECT m.advisor_id, m.account_product_id, p_currency, p_as_of, 'xirr_not_found',
           'období: ' || concat_ws(', ',
               CASE WHEN m.xirr    IS NULL AND m.end_value_date > m.start_date THEN 'celé' END,
               CASE WHEN m.xirr_1y IS NULL AND m.initial_value_1y IS NOT NULL THEN '1 rok' END,
               CASE WHEN m.xirr_3y IS NULL AND m.initial_value_3y IS NOT NULL THEN '3 roky' END,
               CASE WHEN m.xirr_5y IS NULL AND m.initial_value_5y IS NOT NULL THEN '5 let' END)
    FROM account_product_metrics m
    WHERE m.as_of_date = p_as_of
      AND m.currency_code = p_currency
      AND (p_advisor_id IS NULL OR m.advisor_id = p_advisor_id)
      AND ((m.xirr    IS NULL AND m.end_value_date > m.start_date)
        OR (m.xirr_1y IS NULL AND m.initial_value_1y IS NOT NULL)
        OR (m.xirr_3y IS NULL AND m.initial_value_3y IS NOT NULL)
        OR (m.xirr_5y IS NULL AND m.initial_value_5y IS NOT NULL))
    UNION ALL
    SELECT m.advisor_id, m.account_product_id, p_currency, p_as_of, 'twr_gap', m.twr_gap
    FROM account_product_metrics m
    WHERE m.as_of_date = p_as_of
      AND m.currency_code = p_currency
      AND (p_advisor_id IS NULL OR m.advisor_id = p_advisor_id)
      AND m.twr_gap IS NOT NULL;

    SELECT count(*) INTO l_skipped
    FROM account_product_issues i
    WHERE i.currency_code = p_currency AND i.severity = 'error'
      AND (p_advisor_id IS NULL OR i.advisor_id = p_advisor_id);
    RAISE NOTICE 'Spočítáno % držeb k % v %, vynecháno %', l_rows, p_as_of, p_currency, l_skipped;

    IF p_advisor_id IS NULL THEN
        CALL refresh_reports();
    ELSE
        SELECT coalesce(array_agg(c.id), '{}'::bigint[]) INTO l_clients
        FROM clients c
        WHERE c.advisor_id = p_advisor_id;
        CALL refresh_reports(l_clients);
    END IF;
END
$$;


-- ---------------------------------------------------------
-- Recalculation for the signed-in advisor, called by the API.
-- ---------------------------------------------------------
CREATE OR REPLACE FUNCTION refresh_my_reports(p_currency CHAR(3) DEFAULT 'CZK')
RETURNS void
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    l_advisor BIGINT;
BEGIN
    IF session_user <> 'app_backend' THEN
        RAISE EXCEPTION 'Přepočet na vyžádání je vyhrazen pro app_backend' USING ERRCODE = '42501';
    END IF;
    l_advisor := public.current_advisor_id();
    IF l_advisor IS NULL THEN
        RAISE EXCEPTION 'Chybí přihlášený poradce' USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.currencies c WHERE c.code = p_currency) THEN
        RAISE EXCEPTION 'Neznámá měna' USING ERRCODE = 'P0002';
    END IF;

    IF current_setting('lock_timeout') = '0' THEN
        PERFORM set_config('lock_timeout', '30s', true);
    END IF;

    CALL public.refresh_metrics(CURRENT_DATE, p_currency, l_advisor);
END
$$;


-- ---------------------------------------------------------
-- Archiving or restoring a client updates the outputs at once.
-- ---------------------------------------------------------
CREATE OR REPLACE FUNCTION clients_active_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    l_archived BIGINT[];
    l_restored BIGINT[];
BEGIN
    IF NOT EXISTS (SELECT 1 FROM new_rows n JOIN old_rows o ON o.id = n.id
                   WHERE o.is_active <> n.is_active) THEN
        RETURN NULL;
    END IF;

    SELECT array_agg(n.id) FILTER (WHERE o.is_active AND NOT n.is_active),
           array_agg(n.id) FILTER (WHERE NOT o.is_active AND n.is_active)
    INTO l_archived, l_restored
    FROM new_rows n
    JOIN old_rows o ON o.id = n.id;

    IF current_setting('lock_timeout') = '0' THEN
        PERFORM set_config('lock_timeout', '30s', true);
    END IF;
    LOCK TABLE public.rpt_portfolio_products IN SHARE ROW EXCLUSIVE MODE;

    IF l_archived IS NOT NULL THEN
        DELETE FROM public.rpt_client_projection      WHERE client_id = ANY (l_archived);
        DELETE FROM public.rpt_client_projection_info WHERE client_id = ANY (l_archived);
        DELETE FROM public.rpt_client_net_worth     WHERE client_id = ANY (l_archived);
        DELETE FROM public.rpt_client_liabilities   WHERE client_id = ANY (l_archived);
        DELETE FROM public.rpt_client_assets        WHERE client_id = ANY (l_archived);
        DELETE FROM public.rpt_calc_issues          WHERE client_id = ANY (l_archived);
        DELETE FROM public.rpt_client_allocation    WHERE client_id = ANY (l_archived);
        DELETE FROM public.rpt_portfolio_timeseries WHERE client_id = ANY (l_archived);
        DELETE FROM public.rpt_product_timeseries   WHERE client_id = ANY (l_archived);
        DELETE FROM public.rpt_portfolio_summary    WHERE client_id = ANY (l_archived);
        DELETE FROM public.rpt_portfolio_products   WHERE client_id = ANY (l_archived);
    END IF;

    IF l_restored IS NOT NULL THEN
        CALL public.refresh_reports(l_restored);
    END IF;
    RETURN NULL;
END
$$;

DROP TRIGGER IF EXISTS clients_active_changed ON clients;
CREATE TRIGGER clients_active_changed
    AFTER UPDATE ON clients
    REFERENCING OLD TABLE AS old_rows NEW TABLE AS new_rows
    FOR EACH STATEMENT
    EXECUTE FUNCTION clients_active_changed();

COMMIT;
