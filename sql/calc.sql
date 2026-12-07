-- =========================================================
-- Výpočty metrik výnosnosti (PostgreSQL 13)
-- Spustit po reporting.sql. Skript lze spouštět opakovaně.
--
-- Struktura (každý výpočet je jen na jednom místě):
--   czk_rate, convert_amount přepočet měn kurzem ČNB nejvýš 7 dní starým
--   account_product_events   které ocenění a toky držby vstupují do výpočtu
--   calc_series              denní řada sady událostí (jedna držba nebo portfolio):
--                            hodnota, kumulativní toky, index TWR, drawdown
--   calc_timeseries          řádky časových řad pro BI (dny ocenění, zaokrouhleno)
--   calc_returns             výnosnost za celé období a za N let z calc_series
--   calc_returns_wide        totéž jako jeden řádek (return_metrics)
--   calc_account_product_metrics  calc_returns_wide nad jednou držbou
--   holding_allocation       podíly držeb v regionech, měnách, třídách a podtřídách
--                            (pro alokaci a její výnosnost i pro worker výhledu)
--   refresh_reports          výstupy rpt_*: produkty, časové řady, souhrn, alokace,
--                            problémy držeb, ostatní majetek, dluhy a čisté jmění
--   refresh_metrics          metriky držeb (account_product_metrics) a jejich
--                            problémy: chyby a upozornění (account_product_issues)
--   refresh_my_reports       totéž pro jednoho poradce, spouští ho API
--   clients_active_changed   archivace / obnovení klienta se projeví ve výstupech hned
--
-- Souběh: každý zápis do výstupů si nejdřív zamkne rpt_portfolio_products
-- (SHARE ROW EXCLUSIVE). Čtení to neblokuje, dva přepočty se seřadí za sebe
-- a účet jen pro čtení takový zámek získat nemůže.
--
-- Výběr produktů: account_product_metrics a account_product_issues se počítají
-- pro všechny držby (aby refresh_reports po změně is_in_portfolio nemusel
-- přepočítávat metriky). Výstupy rpt_* obsahují jen produkty s is_in_portfolio
-- a jen aktivní (nearchivované) klienty; většina se staví z rpt_portfolio_products.
-- Každý výstup nese jméno klienta (u produktů i účet a název produktu), aby
-- šel přímo použít v BI.
--
-- Konvence výpočtu výnosnosti:
--   * Toky: do výpočtu vstupují druhy s flow_types.direction 'deposit'
--     (vklad), 'withdrawal' (výběr), 'final_withdrawal' (závěrečný výběr,
--     vypořádání prodeje: výběr, který držbu ukončí) a 'income' (výnos:
--     kupón, dividenda); druhy 'none' (např. poplatek strhnutý z držby) ne.
--     Částka se bere v absolutní hodnotě, směr určuje druh toku.
--   * Ocenění = hodnota na konci dne včetně toků toho dne. Hodnota převzetí
--     (takeover_value) se bere jako ocenění, pokud k tomu dni jiné chybí.
--   * Začátek sledování = první ocenění, pokud není po prvním toku;
--     počáteční hodnota = toto ocenění minus toky téhož dne (nejméně 0).
--     Jinak den prvního toku s počáteční hodnotou 0.
--   * Koncová hodnota = poslední ocenění do data výpočtu. Toky po něm se
--     do výpočtu nezahrnou (bez ocenění by vypadaly jako zisk nebo ztráta).
--   * Ukončení držby = dřívější z account_products.end_date a dne
--     závěrečného výběru (do data výpočtu). Koncová hodnota je 0, ocenění
--     od ukončení se nepoužijí. Konec sledování = ukončení, nebo poslední
--     tok, je-li pozdější (vypořádání po ukončení smlouvy).
--     Skutečný výnos z prodeje zná jen zadaný závěrečný výběr. Když chybí
--     a zbývá kladná hodnota (poslední ocenění + toky po něm), dosadí se
--     odhad: její výběr v poslední den (událost artificial_withdrawal,
--     stejnojmenné upozornění). Bez jediného ocenění ji spočítat nejde
--     (missing_withdrawal).
--   * Kurz se hledá jen pro ocenění a toky, které výpočet použije.
--   * Mezi oceněními má držba hodnotu posledního ocenění + toky od něj,
--     po datu koncové hodnoty zůstává zmrazená (výnos 0). Portfolio = součet
--     držeb. Podíl vlastnictví (account_ownership) platí pro celou historii.
--   * Období N let končí datem koncové hodnoty (end_value_date) a začíná
--     o N let dříve. Pokud sledování začalo později, sloupce období jsou NULL.
--     U ukončené držby jde o poslední roky před ukončením.
--   * TWR: zřetězení dílčích výnosů mezi dny ocenění (Modified Dietz) do
--     indexu od začátku sledování. TWR za období = index na konci / index
--     k poslednímu dni ocenění do začátku období, takže tabulky sedí s grafy.
--     XIRR: hodnota na začátku období, toky, koncová hodnota; roční sazba
--     (365denní rok jako Excel), u více kořenů ten, ke kterému dojde
--     výpočet z odhadu 10 % p.a. (viz funkce xirr).
--     Období kratší než rok se neanualizuje (GIPS 2.A.12): twr_annualized
--     je NULL a xirr je kumulativní výnos za období, spočítaný přímo
--     z růstu za období (viz funkce xirr_log_growth).
--   * V období N let se držba převzatá do portfolia během období počítá
--     jako vklad (net_deposits_Ny), na začátku období v portfoliu nebyla.
--   * Platí: end_value = initial_value_Ny + net_deposits_Ny - income_Ny + gain_Ny.
--   * Součet gain_1y produktů se nemusí rovnat gain_1y portfolia: produkt
--     sledovaný kratší dobu má 1y NULL a období produktu končí jeho
--     vlastním end_value_date.
-- =========================================================
BEGIN;
SET LOCAL client_min_messages = warning;        -- bez hlášek o DROP ... CASCADE

-- Úklid předchozích verzí: změnil se návratový typ, souhrn je v refresh_reports
-- a calc_portfolio_returns nahradily výstupy (odstraní ji DROP TYPE ... CASCADE)
DROP PROCEDURE IF EXISTS refresh_portfolio_summary();
DROP PROCEDURE IF EXISTS refresh_metrics(DATE, CHAR(3));   -- přibyl parametr p_advisor_id
DROP PROCEDURE IF EXISTS refresh_reports();                -- přibyl parametr p_client_ids
DROP FUNCTION IF EXISTS calc_portfolio_returns(BIGINT, CHAR(3), INT[]);
DROP FUNCTION IF EXISTS calc_account_product_metrics(BIGINT, DATE, CHAR(3));
DROP TYPE IF EXISTS holding_event CASCADE;      -- spolu s funkcemi níže, vzniknou znovu
DROP TYPE IF EXISTS return_metrics CASCADE;


-- ---------------------------------------------------------
-- Přepočet měn
-- exchange_rates: 1 jednotka měny = rate Kč, jako na kurzovním lístku ČNB;
-- kurzy ČNB stahuje worker každý den (worker/exchange_rates.py). Koruna je
-- základ: do korun a z korun stačí kurz jedné měny, mezi dvěma cizími
-- měnami se počítá přes korunu.
-- Použije se poslední kurz k danému dni, nejvýš 7 dní starý. ČNB vyhlašuje
-- kurzy v pracovní dny kolem 14:30; přes Vánoce nebo Velikonoce bývá poslední
-- kurz starý až 6 dní (dny volna a den, kdy ještě nevyšel). Starší kurz se
-- nepoužije: přepočet vrátí NULL a držba se v reportu objeví jako
-- missing_rate, místo aby se tiše přepočetla zastaralým kurzem (třeba když
-- se kurzy přestanou stahovat).
-- ---------------------------------------------------------

-- Starší databáze měla kurzy vůči euru (1 EUR = rate jednotek měny). Jednou
-- se převedou na koruny: kurz měny ke dni = kurz koruny / kurz měny (oba
-- vůči euru), kurz eura = kurz koruny. Kurz koruny se hledá stejně jako při
-- přepočtu: poslední k danému dni, nejvýš 7 dní starý. Kurz, ke kterému
-- žádný kurz koruny není, převést nejde a smaže se s varováním (do korun ho
-- nešlo použít ani dřív). Převedená tabulka má omezení exchange_rates_not_base.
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

DROP FUNCTION IF EXISTS eur_rate(CHAR(3), DATE);                -- kurzy vůči euru (starší verze)


-- ---------------------------------------------------------
-- XIRR: roční sazba r, při které je současná hodnota toků nulová,
--   Σ a_i / (1 + r)^((d_i - d_1) / 365) = 0,
-- stejná definice jako funkce XIRR v Excelu (365denní rok). Částky jsou
-- z pohledu investora: vklad -, výběr, výnos a koncová hodnota +.
-- Hledá se růst za celé období místo roční sazby (logaritmická
-- transformace): u = ln((1 + r)^T), kde T je délka období v letech
-- a s_i = podíl období od prvního toku (0 až 1):
--   f(u) = Σ a_i · e^(-u · s_i) = 0.
-- Je to tatáž rovnice v jiné proměnné: (1 + r)^(-t_i) = e^(-u · s_i) a
-- u a r si pro r > -1 odpovídají jedna ku jedné, kořeny jsou tedy stejné.
-- Krátké i dlouhé období ale mají stejný rozsah hledání |u| <= 50 (růst
-- za celé období e^-50 až e^50) a výpočet nepřeteče. Z u se pak přímo
-- spočítá výsledek: za celé období e^u - 1, ročně e^(u / T) - 1.
--  1) Newtonova metoda od 10 % p.a.,
--  2) když nedojde k řešení: změna znaménka f po krocích 0,25 nejblíž
--     odhadu (střídavě vpravo a vlevo) a bisekce v nalezeném intervalu.
--     Najde i kořen, když má f na krajích rozsahu stejné znaménko.
-- Má-li rovnice víc kořenů (jen když se znaménko toků mění víckrát),
-- vrací ten, ke kterému dojde Newtonova metoda z 10 % p.a., jako Excel
-- s výchozím odhadem; když nedojde, ten nejbližší odhadu.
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


-- Růst za celé období u = ln(1 + výnos za období). -Infinity = nic se
-- nevrátilo (ztráta 100 %). NULL: méně než dva toky, nulová délka období,
-- žádný záporný tok (nic nevloženo) nebo kořen v rozsahu není.
CREATE OR REPLACE FUNCTION xirr_log_growth(p_dates DATE[], p_amounts NUMERIC[])
RETURNS DOUBLE PRECISION
LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    c_limit CONSTANT DOUBLE PRECISION := 50;     -- rozsah hledání |u|
    c_step  CONSTANT DOUBLE PRECISION := 0.25;   -- krok hledání změny znaménka
    n       INT := coalesce(array_length(p_amounts, 1), 0);
    d1      DATE;
    T       DOUBLE PRECISION;                    -- délka období v letech
    s       DOUBLE PRECISION[];                  -- podíl období od prvního toku
    a       DOUBLE PRECISION[];
    u0      DOUBLE PRECISION;                    -- odhad: 10 % p.a.
    u       DOUBLE PRECISION;
    u_new   DOUBLE PRECISION;
    f       DOUBLE PRECISION;
    df      DOUBLE PRECISION;
    x       DOUBLE PRECISION;
    f_x     DOUBLE PRECISION;
    right_u DOUBLE PRECISION;                    -- dosud prohledáno vpravo / vlevo od odhadu
    right_f DOUBLE PRECISION;
    left_u  DOUBLE PRECISION;
    left_f  DOUBLE PRECISION;
    lo      DOUBLE PRECISION;                    -- interval se změnou znaménka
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
        RETURN NULL;                             -- všechny toky v jeden den
    END IF;
    FOR i IN 1..n LOOP
        s[i] := (p_dates[i] - d1) / 365.0 / T;
        a[i] := p_amounts[i];
        has_pos := has_pos OR a[i] > 0;
        has_neg := has_neg OR a[i] < 0;
    END LOOP;

    IF NOT has_neg THEN
        RETURN NULL;                             -- nic nevloženo
    ELSIF NOT has_pos THEN
        RETURN '-Infinity';                      -- nic se nevrátilo: ztráta 100 %
    END IF;

    BEGIN
        -- 1) Newtonova metoda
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

        -- 2) Nejbližší změna znaménka od odhadu, střídavě vpravo a vlevo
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
            RETURN NULL;                         -- v rozsahu není řešení
        END IF;

        -- Bisekce: z intervalu se ponechá polovina, kde se znaménko mění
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


-- XIRR jako roční sazba (jako funkce XIRR v Excelu): e^(u / T) - 1.
-- Přepočet výnosnosti (calc_returns) bere výsledek přímo z u.
CREATE OR REPLACE FUNCTION xirr(p_dates DATE[], p_amounts NUMERIC[])
RETURNS NUMERIC
LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    u DOUBLE PRECISION := xirr_log_growth(p_dates, p_amounts);
    T DOUBLE PRECISION;
BEGIN
    IF u = '-Infinity' THEN
        RETURN -1;                               -- ztráta 100 %
    END IF;
    SELECT (max(d) - min(d)) / 365.0 INTO T FROM unnest(p_dates) AS d;
    RETURN round((exp(u / T) - 1)::numeric, 10);
EXCEPTION
    WHEN numeric_value_out_of_range THEN
        RETURN NULL;                             -- roční sazba velmi krátkého období přeteče
END
$$;




-- ---------------------------------------------------------
-- Typy
-- ---------------------------------------------------------
-- Událost držby v měně výpočtu; částka je kladná, směr určuje druh.
-- artificial_withdrawal = výběr zbývající hodnoty ukončené držby dosazený
-- výpočtem (počítá se jako výběr).
CREATE TYPE holding_event AS (
    holding_id BIGINT,          -- account_product_id
    event_date DATE,
    kind       TEXT,            -- start | valuation | end | deposit | withdrawal | artificial_withdrawal | income
    amount     NUMERIC
);

-- Výsledek výpočtu jedné držby nebo portfolia (pořadí = sloupce v tabulkách metrik)
CREATE TYPE return_metrics AS (
    start_date        DATE,     -- začátek sledování
    end_value_date    DATE,     -- datum koncové hodnoty = konec všech období
    initial_value     NUMERIC,
    deposits          NUMERIC,
    withdrawals       NUMERIC,
    income            NUMERIC,
    end_value         NUMERIC,
    xirr              NUMERIC,  -- 0.0612 = 6,12 % p.a.; období kratší než rok kumulativně
    twr               NUMERIC,  -- kumulativní
    twr_annualized    NUMERIC,  -- jen pro období >= 1 rok
    initial_value_1y  NUMERIC,  -- hodnota na začátku období
    net_deposits_1y   NUMERIC,  -- vklady - výběry (+ převzaté držby)
    income_1y         NUMERIC,
    gain_1y           NUMERIC,
    twr_1y            NUMERIC,
    xirr_1y           NUMERIC,
    initial_value_3y  NUMERIC,
    net_deposits_3y   NUMERIC,
    income_3y         NUMERIC,
    gain_3y           NUMERIC,
    twr_3y            NUMERIC,  -- kumulativní
    twr_3y_annualized NUMERIC,  -- p.a.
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
-- Události jedné držby k datu (100 % držby, v měně výpočtu)
-- start (počáteční hodnota), ocenění mezi začátkem a koncem, end (koncová
-- hodnota) a toky. U ukončené držby bez zadaného závěrečného výběru navíc
-- artificial_withdrawal: výběr zbývající hodnoty dosazený výpočtem.
-- Pravidla výběru viz Konvence v záhlaví.
-- Když držbu spočítat nejde, vrátí jediný řádek bez data a s důvodem
-- v kind: no_data, no_valuation, missing_rate, missing_withdrawal.
-- ---------------------------------------------------------
CREATE FUNCTION account_product_events(
    p_account_product_id BIGINT,
    p_as_of              DATE,
    p_currency           CHAR(3))
RETURNS SETOF holding_event
LANGUAGE plpgsql STABLE AS $$
DECLARE
    l_end_date  DATE;            -- account_products.end_date, pokud nastalo do data výpočtu
    l_final     DATE;            -- den závěrečného výběru (druh final_withdrawal)
    l_closed    DATE;            -- ukončení: dřívější z obou
    l_vd        DATE[];          -- ocenění: data
    l_vv        NUMERIC[];       --          hodnoty (po přepočtu v měně výpočtu)
    l_vc        CHAR(3)[];       --          měny
    l_fd        DATE[];          -- toky: data
    l_fa        NUMERIC[];       --       částky, kladné (po přepočtu v měně výpočtu)
    l_fc        CHAR(3)[];       --       měny
    l_fk        TEXT[];          --       deposit / withdrawal / income
    l_nv        INT;
    l_nf        INT;
    l_start     DATE;
    l_init      NUMERIC := 0;
    l_end       DATE;
    l_end_value NUMERIC;
    l_rest      NUMERIC;         -- hodnota ukončené držby, která nebyla vybrána
    l_assumed   NUMERIC;         -- dosazený výběr zbývající hodnoty
    l_issue     TEXT;            -- důvod, proč držbu spočítat nejde
    i           INT;
BEGIN
    SELECT CASE WHEN ap.end_date <= p_as_of THEN ap.end_date END INTO l_end_date
    FROM account_products ap
    WHERE ap.id = p_account_product_id;
    IF NOT FOUND THEN
        RETURN;
    END IF;

    -- Toky do data výpočtu druhů, které do výpočtu vstupují; zatím bez
    -- přepočtu. Závěrečný výběr se počítá jako výběr a navíc ukončí držbu.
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

    l_closed := least(l_end_date, l_final);           -- LEAST přeskočí NULL

    -- Ocenění do data výpočtu, u ukončené držby jen před ukončením
    -- (+ hodnota převzetí, pokud k tomu dni ocenění chybí); zatím bez přepočtu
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

    -- Začátek a konec sledování (jen podle dat)
    l_start := least(l_vd[1], l_fd[1]);              -- první ocenění nebo tok
    IF l_start IS NULL THEN
        l_issue := 'no_data';
    ELSIF l_closed IS NOT NULL THEN
        l_end := greatest(l_closed, l_fd[l_nf]);     -- pozdější tok (vypořádání) posune konec
    ELSIF l_nv > 0 THEN
        l_end := l_vd[l_nv];                         -- poslední ocenění
        l_nf  := (SELECT count(*) FROM unnest(l_fd) AS d WHERE d <= l_end);  -- toky po něm vypadnou
    ELSE
        l_issue := 'no_valuation';                   -- otevřená držba bez ocenění
    END IF;

    -- Přepočet jen toho, co výpočet použije; chybějící kurz = neúplná data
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
        -- Ocenění v den začátku je stav po tocích toho dne: počáteční
        -- hodnota je ocenění minus tyto toky (nejméně 0)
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
            -- Ukončená držba bez zadaného závěrečného výběru: zbývá-li kladná
            -- hodnota (poslední ocenění + toky po něm), dosadí se její výběr.
            -- Je to odhad, skutečný výnos z prodeje zná jen závěrečný výběr.
            -- Bez jediného ocenění nevíme, kolik zbývalo.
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
-- Denní řada sady událostí (jedna držba nebo celé portfolio)
-- Řádek = den s událostí, vzestupně. Hodnota na konci dne, toky
-- kumulativně od začátku, index TWR od začátku sledování (mění se jen
-- v den ocenění) a pokles od jeho dosavadního maxima. Bez zaokrouhlení.
-- ---------------------------------------------------------
CREATE FUNCTION calc_series(p_events holding_event[])
RETURNS TABLE (
    value_date    DATE,
    value         NUMERIC,       -- hodnota na konci dne
    initial_value NUMERIC,       -- součet počátečních hodnot držeb zahájených do data
    deposits      NUMERIC,       -- kumulativně od začátku
    withdrawals   NUMERIC,
    income        NUMERIC,
    is_valuation  BOOLEAN,       -- některá držba má ten den bod ocenění (start / ocenění / konec)
    twr           NUMERIC,       -- kumulativní TWR; NULL po dílčí ztrátě >= 100 %
    drawdown      NUMERIC,       -- index TWR / jeho dosavadní maximum - 1
    twr_gaps      INT,
    gap_start     DATE)
LANGUAGE plpgsql STABLE AS $$
#variable_conflict use_column
DECLARE
    r        RECORD;
    l_first  BOOLEAN := TRUE;
    l_t      DATE;               -- začátek dílčího období
    l_vprev  NUMERIC;            -- hodnota na začátku dílčího období
    l_cf     NUMERIC;
    l_s1     NUMERIC := 0;       -- toky v dílčím období
    l_s2     NUMERIC := 0;       -- toky vážené dny od začátku dílčího období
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

    -- Hodnota držby v den t = kotva posledního bodu (start / valuation / end)
    -- <= t + toky držby do t; kotva = hodnota bodu minus toky držby do konce
    -- jeho dne (u startu nic, toky toho dne jsou až po něm). Změny kotev a toky
    -- se sčítají napříč držbami, kumulativní součet za dny je hodnota sady.
    FOR r IN
        WITH ev AS (
            SELECT e.holding_id, e.event_date AS d, e.kind, e.amount,
                   CASE e.kind WHEN 'start' THEN 1 WHEN 'valuation' THEN 2
                               WHEN 'end' THEN 3 ELSE 0 END AS ord,           -- 0 = tok
                   CASE e.kind WHEN 'deposit'    THEN e.amount
                               WHEN 'withdrawal' THEN -e.amount
                               WHEN 'artificial_withdrawal' THEN -e.amount   -- dosazený výběr
                               WHEN 'income'     THEN -e.amount END AS flow  -- z pohledu držby
            FROM unnest(p_events) e
        ),
        anchored AS (
            SELECT ev.*,
                   CASE WHEN ev.kind = 'start' THEN ev.amount
                        ELSE ev.amount - coalesce(sum(ev.flow)
                             OVER (PARTITION BY ev.holding_id ORDER BY ev.d), 0)  -- RANGE = celý den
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
            -- toky prvního dne jsou už v hodnotě na jeho konci
            l_first := FALSE;
            l_t     := r.d;
            l_vprev := r.v;
        ELSE
            -- externí tok dne z pohledu držby: vklad / převzetí +, výběr / výnos -
            l_cf := r.ent + r.dep - r.wd - r.inc;
            l_s1 := l_s1 + l_cf;
            l_s2 := l_s2 + l_cf * (r.d - l_t);

            IF r.pt THEN                         -- konec dílčího období (Modified Dietz)
                l_den  := l_vprev + l_s1 - l_s2 / (r.d - l_t);
                l_gain := r.v - l_vprev - l_s1;
                IF l_den > 0 THEN
                    IF l_growth IS NOT NULL THEN
                        l_r := l_gain / l_den;
                        -- zaokrouhlení drží délku čísla NUMERIC v rozumných mezích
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
-- Časová řada pro BI: dny ocenění, částky zaokrouhlené na haléře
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
-- Výnosnost sady událostí za celé období (period_years NULL) a za každé
-- období z p_years, na které je dost historie.
-- ---------------------------------------------------------
CREATE FUNCTION calc_returns(
    p_events holding_event[],
    p_years  INT[] DEFAULT '{1,3,5}')
RETURNS TABLE (
    period_years   INT,          -- NULL = celé sledované období
    period_start   DATE,
    period_end     DATE,
    initial_value  NUMERIC,      -- celé období: počáteční hodnoty držeb; N let: hodnota na konci dne period_start
    deposits       NUMERIC,      -- N let: včetně držeb převzatých během období
    withdrawals    NUMERIC,
    income         NUMERIC,
    end_value      NUMERIC,
    gain           NUMERIC,
    twr            NUMERIC,      -- kumulativní
    twr_annualized NUMERIC,      -- N let: p.a.; celé období jen >= 1 rok
    xirr           NUMERIC,      -- p.a.; celé období kratší než rok: kumulativně
    twr_gap        TEXT)
LANGUAGE plpgsql STABLE AS $$
#variable_conflict use_column
DECLARE
    l_d       DATE[];
    l_v       NUMERIC[];
    l_in      NUMERIC[];         -- kumulativně: počáteční hodnoty držeb
    l_dep     NUMERIC[];         -- kumulativně: vklady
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
    l_u       DOUBLE PRECISION;  -- XIRR: ln růstu za období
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

    -- 0 = celé sledované období, jinak N let zpět od posledního dne
    FOREACH l_y IN ARRAY 0 || coalesce(p_years, '{}') LOOP
        CONTINUE WHEN l_y IS NULL OR l_y < 0;
        l_p := CASE WHEN l_y = 0 THEN l_d[1]
                    ELSE (l_d[n] - make_interval(years => l_y))::date END;
        CONTINUE WHEN l_p < l_d[1];              -- krátká historie: období se nevykazuje

        -- poslední den <= začátek období
        l_i0 := 1;
        WHILE l_i0 < n AND l_d[l_i0 + 1] <= l_p LOOP
            l_i0 := l_i0 + 1;
        END LOOP;

        period_years := NULLIF(l_y, 0);
        period_start := l_p;
        period_end   := l_d[n];
        IF l_y = 0 THEN                          -- celé období včetně prvního dne
            initial_value := round(l_in[n], 2);
            deposits      := round(l_dep[n], 2);
            withdrawals   := round(l_wd[n], 2);
            income        := round(l_inc[n], 2);
        ELSE                                     -- N let po konci dne l_p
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
            -- Období kratší než rok se neanualizují (GIPS 2.A.12)
            l_years := CASE WHEN l_y > 0 THEN l_y ELSE (l_d[n] - l_p) / 365.25 END;

            IF l_gaps[n] > l_gaps[l_i0] THEN
                SELECT string_agg(format('%s až %s', l_gs[g.i], l_d[g.i]), ', ' ORDER BY g.i)
                INTO twr_gap
                FROM generate_series(l_i0 + 1, n) AS g(i)
                WHERE l_gs[g.i] IS NOT NULL;
            END IF;

            -- TWR z indexu: konec / poslední den do začátku období
            l_growth := CASE WHEN twr_gap IS NULL THEN (1 + l_twr[n]) / (1 + l_twr[l_i0]) END;
            IF l_growth IS NOT NULL THEN
                twr := round(l_growth - 1, 10);
                IF l_years >= 1 THEN
                    twr_annualized := round(power(l_growth, 1 / l_years) - 1, 10);
                END IF;
            END IF;

            -- XIRR z pohledu investora: počáteční hodnota a vklad -, výběr / výnos +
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
            -- Výsledek přímo z růstu za období u: období kratší než rok
            -- kumulativně e^u - 1, jinak ročně e^(u / T), T = délka v letech
            -- (365denní rok jako XIRR). -Infinity = nic se nevrátilo.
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
-- Výnosnost sady událostí jako jeden řádek: celé období + 1, 3 a 5 let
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
    HAVING count(*) > 0                          -- bez událostí žádný řádek
$$;


-- ---------------------------------------------------------
-- Metriky jedné držby k datu (100 % držby). Vrací 0 nebo 1 řádek: držba,
-- kterou spočítat nejde (řádek s důvodem bez data), žádný.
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
-- Pojistka před každým přepočtem
--  * spustit ho smí jen vlastník tabulek, jeho člen nebo funkce běžící
--    jménem vlastníka,
--  * ve schématu public nesmí být funkce ani operátory cizí role: přepočet
--    běží s právy vlastníka a cizí funkce pojmenovaná jako vestavěná
--    (abs, round ...) by se mohla spustit místo ní. Cizí je role, která není
--    vlastníkem ani jeho členem.
-- Funkce sama vidí jen pg_catalog, podstrčit ji tedy nejde. Procedury
-- přepočtu ji volají jako první příkaz; funkce SECURITY DEFINER (trigger
-- klienta, refresh_my_reports) nemají public v search_path vůbec.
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
-- Měny a data, ke kterým se staví výstupy majetku, dluhů a čistého jmění:
-- každá měna, ve které existují metriky, k datu jejich posledního výpočtu.
-- CZK vždy (klient může mít jen majetek a dluhy, žádné držby).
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
-- Rozložení každé držby (CZK) do položek dimenzí region, měna, třída a
-- podtřída. Používá ho přepočet výstupů (rpt_client_allocation) i worker
-- výhledu portfolia, takže obě místa počítají podle stejných pravidel:
--  * použije se celý poslední snímek vah produktu k datu ocenění
--    (ne poslední řádek každé položky, jinak by zůstaly položky,
--    které novější factsheet už neobsahuje),
--  * součet vah 99 % a víc se dorovná na 100 % (zaokrouhlení factsheetu),
--  * součet pod 99 % a produkty bez vah jdou zbytkem do „Nezařazeno“,
--  * třída se odvozuje z vah podtříd (product_subclass_weights).
-- share = podíl držby v položce (podíly jedné držby a dimenze dají 1),
-- value_czk = share × hodnota držby. Vrací i prodané produkty (hodnota 0),
-- aby šly rozdělit jejich zisky; parent_code = u podtřídy kód její třídy.
-- Vychází z rpt_portfolio_products, proto platí stav posledního přepočtu.
-- p_client_ids: NULL = všichni klienti, jinak jen vyjmenovaní.
-- ---------------------------------------------------------
DROP FUNCTION IF EXISTS holding_allocation(BIGINT[]);   -- změna vracených sloupců
CREATE FUNCTION holding_allocation(p_client_ids BIGINT[] DEFAULT NULL)
RETURNS TABLE (advisor_id BIGINT, client_id BIGINT, account_product_id BIGINT,
               product_id BIGINT, as_of_date DATE, dimension TEXT, item_code TEXT,
               item_name TEXT, parent_code TEXT, sort_order INT, share NUMERIC,
               value_czk NUMERIC)
LANGUAGE sql STABLE
SET search_path = pg_catalog, pg_temp AS $$     -- public záměrně chybí, vše je kvalifikované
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
        -- název s třídou, protože „Nezařazeno“ má každá třída;
        -- pořadí: nejdřív podle třídy, uvnitř třídy podle podtřídy
        SELECT 'subclass', x.product_id, x.as_of_date,
               s.code, k.name || ' – ' || s.name, k.code::text,
               k.sort_order * 100 + s.sort_order, x.weight
        FROM public.product_subclass_weights x
        JOIN public.product_subclasses s ON s.id = x.product_subclass_id
        JOIN public.product_classes    k ON k.id = s.product_class_id
    ),
    snap AS (           -- datum platného snímku vah pro každou držbu a dimenzi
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
        -- zařazená část
        SELECT advisor_id, client_id, account_product_id, product_id, as_of_date, end_value,
               dimension, item_code, item_name, parent_code, sort_order,
               weight / CASE WHEN weight_sum >= 0.99 THEN weight_sum ELSE 1 END AS share
        FROM picked
        UNION ALL
        -- zbytek do 100 % a držby bez vah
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
-- Přestavění výstupů pro BI z posledních spočítaných metrik.
-- Do výstupů jdou jen produkty s is_in_portfolio a aktivní klienti:
-- vybírá je rpt_portfolio_products a ostatní výstupy se staví z jeho řádků
-- (problémy držeb z account_product_issues se stejným výběrem).
-- p_client_ids: NULL = všichni klienti, jinak jen vyjmenovaní (výstupy
-- jednoho klienta na ostatních nezávisí; prázdné pole = nikdo).
-- ---------------------------------------------------------
CREATE OR REPLACE PROCEDURE refresh_reports(p_client_ids BIGINT[] DEFAULT NULL)
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    PERFORM public.assert_refresh_allowed();

    -- Jeden zápis do výstupů v jednu chvíli (viz Souběh v záhlaví).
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

    -- 1) Produkty v portfoliích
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
        -- období: částky podílem klienta, výnosnost beze změny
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
      AND c.is_active                    -- archivovaní klienti se vynechávají
      AND (p_client_ids IS NULL OR c.id = ANY (p_client_ids));

    -- 2) Časové řady a souhrn portfolia. Události každé držby se načtou
    --    jednou (k datu jejích posledních metrik, částky podílem klienta)
    --    a použijí se pro řadu produktu, řadu portfolia i souhrn.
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
    -- souhrn: částky za celé období jako součty detailu (sedí s ním)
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

    -- 3) Alokace podle regionů, měn, tříd a podtříd (jen CZK) a výnosnost
    --    každé položky. Podíl každé držby v položce počítá holding_allocation()
    --    (prodané produkty podle posledního složení). Položka se počítá jako
    --    malé portfolio, stejně jako souhrn portfolia v kroku 2:
    --    * částky za celé období = součet částek produktů × podíl
    --      (částky položek jedné dimenze dají dohromady souhrn portfolia),
    --    * výnosnost a období 1, 3 a 5 let = calc_returns_wide nad událostmi
    --      držeb, jejichž částky se vynásobí podílem držby v položce,
    --    * položka končí ve stejný den jako portfolio klienta (nulové ocenění
    --      pomocné držby 0 na jeho konci), takže období 1, 3 a 5 let pokrývají
    --      stejné dny jako souhrn, i u položky jen z prodaných produktů.
    --    Výnos produktu tak připadne všem jeho částem stejným dílem; přesný
    --    je jen u produktu, který leží celý v jedné položce.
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
    holdings AS (       -- události každé držby jednou, částky podílem klienta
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
    ends AS (           -- poslední den portfolia klienta = konec všech období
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

    -- 4) Problémy držeb (account_product_issues z refresh_metrics): chyby
    --    i upozornění, po klientech a se jmény. Stejný výběr jako produkty
    --    v kroku 1: jen produkty s is_in_portfolio a aktivní klienti.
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

    -- 5) Ostatní majetek: poslední ocenění do data výpočtu, jinak pořizovací
    --    cena. Přepočet kurzem ke dni ocenění, částka podílem klienta.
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

    -- 6) Dluhy: poslední zůstatek do data výpočtu, jinak jistina.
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

    -- 7) Čisté jmění = držby v portfoliu + ostatní majetek - dluhy.
    --    Položky bez kurzu (hodnota NULL) v součtech chybí, viz unconverted_count.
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
-- Přepočet metrik držeb k datu a přestavění výstupů
-- p_advisor_id: NULL = všichni poradci, jinak jen držby a klienti jednoho.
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

    -- Stejný zámek jako refresh_reports: dva přepočty se seřadí za sebe.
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
    SELECT ap.id, a.advisor_id, p_as_of, p_currency, m.*     -- m.* v pořadí return_metrics
    FROM account_products ap
    JOIN accounts a ON a.id = ap.account_id
    CROSS JOIN LATERAL calc_account_product_metrics(ap.id, p_as_of, p_currency) m
    WHERE p_advisor_id IS NULL OR a.advisor_id = p_advisor_id;

    GET DIAGNOSTICS l_rows = ROW_COUNT;

    -- Problémy držeb (kódy viz reporting.sql): držba, kterou spočítat nešlo,
    -- nesmí z reportu zmizet beze stopy a výsledek s výhradou musí jít
    -- poznat. Výstup po klientech rpt_calc_issues z nich staví refresh_reports.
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
    flows AS (          -- toky do data výpočtu, které do výpočtu vstupují
        SELECT f.account_product_id, f.flow_date, ft.direction
        FROM account_product_flows f
        JOIN flow_types ft ON ft.id = f.flow_type_id
        WHERE f.flow_date <= p_as_of AND ft.direction <> 'none'
    )
    -- Chyba: držba bez metrik, důvod vrací account_product_events
    SELECT h.advisor_id, h.id, p_currency, p_as_of,
           coalesce((SELECT e.kind FROM account_product_events(h.id, p_as_of, p_currency) e
                     WHERE e.event_date IS NULL), 'not_calculable'),
           NULL
    FROM holdings h
    WHERE NOT h.calculated
    UNION ALL
    -- Ukončená držba bez závěrečného výběru: výpočet dosadil výběr zbývající hodnoty
    SELECT h.advisor_id, h.id, p_currency, p_as_of, 'artificial_withdrawal',
           format('chybí závěrečný výběr, dosazen výběr zbývající hodnoty %s %s k %s (celá držba)',
                  round(e.amount, 2), p_currency, e.event_date)
    FROM holdings h
    CROSS JOIN LATERAL account_product_events(h.id, p_as_of, p_currency) e
    WHERE h.calculated AND h.end_date <= p_as_of AND e.kind = 'artificial_withdrawal'
    UNION ALL
    -- Toky před převzetím: hodnota převzetí se počítá jako ocenění
    SELECT h.advisor_id, h.id, p_currency, p_as_of, 'flows_before_takeover',
           format('toky před převzetím %s: %s', h.takeover_date, count(*))
    FROM holdings h
    JOIN flows f ON f.account_product_id = h.id AND f.flow_date < h.takeover_date
    WHERE h.calculated AND h.takeover_value IS NOT NULL AND h.takeover_date <= p_as_of
    GROUP BY h.advisor_id, h.id, h.takeover_date
    UNION ALL
    -- Výnos u akumulačního produktu: reinvestovaný výnos je už v ocenění
    SELECT h.advisor_id, h.id, p_currency, p_as_of, 'income_on_accumulating',
           format('výnosy u akumulačního produktu: %s', count(*))
    FROM holdings h
    JOIN products p ON p.id = h.product_id AND p.distribution_frequency = 0
    JOIN flows f ON f.account_product_id = h.id AND f.direction = 'income'
    WHERE h.calculated
    GROUP BY h.advisor_id, h.id
    UNION ALL
    -- XIRR bez řešení v období, které jinak spočítat šlo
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
        -- prázdné pole (poradce bez klientů) = nikdo, NULL by znamenalo všechny
        SELECT coalesce(array_agg(c.id), '{}'::bigint[]) INTO l_clients
        FROM clients c
        WHERE c.advisor_id = p_advisor_id;
        CALL refresh_reports(l_clients);
    END IF;
END
$$;


-- ---------------------------------------------------------
-- Přepočet na vyžádání pro přihlášeného poradce (volá API po zadání dat).
-- Spočítá k dnešku jen jeho držby a přestaví jen výstupy jeho klientů,
-- cizí data nečte ani nepřepisuje.
-- SECURITY DEFINER: API do výstupních tabulek zapisovat nesmí. Poradce se
-- bere z přihlášení (current_advisor_id), nejde zadat parametrem. Role pro
-- BI funkci použít nemůže.
-- ---------------------------------------------------------
CREATE OR REPLACE FUNCTION refresh_my_reports(p_currency CHAR(3) DEFAULT 'CZK')
RETURNS void
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $$     -- public záměrně chybí, vše je kvalifikované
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

    -- Na běžící noční přepočet nečekat donekonečna: API vrátí 503 a klient
    -- požadavek zopakuje.
    IF current_setting('lock_timeout') = '0' THEN
        PERFORM set_config('lock_timeout', '30s', true);
    END IF;

    CALL public.refresh_metrics(CURRENT_DATE, p_currency, l_advisor);
END
$$;


-- ---------------------------------------------------------
-- Archivace / obnovení klienta (clients.is_active) se ve výstupech
-- projeví hned, ne až při dalším přepočtu:
--  * archivace: výstupy klienta se smažou (ostatní klienty neovlivní),
--  * obnovení: přestaví se výstupy jen obnovených klientů.
-- SECURITY DEFINER: API výstupní tabulky jen čte. Triggerovou funkci
-- nelze volat přímo. Trigger na úrovni příkazu: hromadná změna = jeden běh.
-- ---------------------------------------------------------
CREATE OR REPLACE FUNCTION clients_active_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $$     -- public záměrně chybí, vše je kvalifikované
DECLARE
    l_archived BIGINT[];
    l_restored BIGINT[];
BEGIN
    -- Běžná změna klienta (jméno, kontakt): nic dalšího se neděje.
    IF NOT EXISTS (SELECT 1 FROM new_rows n JOIN old_rows o ON o.id = n.id
                   WHERE o.is_active <> n.is_active) THEN
        RETURN NULL;
    END IF;

    SELECT array_agg(n.id) FILTER (WHERE o.is_active AND NOT n.is_active),
           array_agg(n.id) FILTER (WHERE NOT o.is_active AND n.is_active)
    INTO l_archived, l_restored
    FROM new_rows n
    JOIN old_rows o ON o.id = n.id;

    -- Stejný zámek jako přepočet, vždy jako první: mazání při archivaci se
    -- s běžícím přepočtem seřadí a nemůže s ním uváznout.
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
