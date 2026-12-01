-- =========================================================
-- Drobné úpravy a pravidla pro všechny tabulky (PostgreSQL 13)
-- Aditivní a opakovatelné. Spustit jako vlastník tabulek jako poslední
-- skript (po report_storage.sql): přístup BI a statistiky níže se týkají
-- všech tabulek, které v tu chvíli existují.
-- =========================================================
BEGIN;

-- Sjednocení typu cizího klíče s flow_types.id (BIGINT).
DO $$
BEGIN
    IF (SELECT data_type FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'account_product_flows'
          AND column_name = 'flow_type_id') <> 'bigint' THEN
        ALTER TABLE public.account_product_flows ALTER COLUMN flow_type_id TYPE BIGINT;
    END IF;
END $$;

-- Přihlášení nerozlišuje velikost písmen v e-mailu: stejný e-mail lišící se
-- jen velikostí písmen nesmí existovat dvakrát. Index zároveň slouží
-- přihlašovací funkci app_login_user.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.users GROUP BY lower(email) HAVING count(*) > 1) THEN
        RAISE WARNING 'users: existují e-maily lišící se jen velikostí písmen, index users_email_lower_uq nevytvořen';
    ELSE
        CREATE UNIQUE INDEX IF NOT EXISTS users_email_lower_uq ON public.users (lower(email));
    END IF;
END $$;


-- ---------------------------------------------------------
-- Pravidla vstupu i v databázi
-- API data kontroluje (app/schemas/common.py, routery toků a závazků).
-- Stejná pravidla platí i pro zápis mimo API (ruční SQL, import), aby výpočty
-- nikdy nedostaly data, která by API nepustilo:
--  * data od roku 1900 do roku 2200; den, kdy se něco už stalo (ocenění,
--    tok, zůstatek, kurz, převzetí …), nejvýš o den později než dnes
--    (stejná rezerva na časová pásma jako v API),
--  * částky v absolutní hodnotě pod 10^24 (API: nejvýš 24 číslic před
--    čárkou); podmínka zároveň vyloučí NaN, které NUMERIC jinak přijme
--    (NaN >= 0 platí, NaN < 10^24 ne),
--  * ocenění produktu, pořizovací cena majetku, úrok a splátka závazku
--    nejsou záporné; splatnost a konec fixace nejsou před začátkem úvěru,
--  * tok druhu, který vstupuje do výpočtu (flow_types.direction), má kladnou
--    částku – trigger níže, CHECK nesmí číst jinou tabulku.
-- PostgreSQL předpokládá, že výsledek CHECK se pro uložený řádek nemění.
-- Podmínka s CURRENT_DATE se časem může změnit jen ze „ne“ na „ano“
-- (budoucí den zestárne), uložený řádek ji proto splňuje vždy.
-- Omezení se přidají jako NOT VALID (platí pro každý nový a změněný řádek)
-- a potom se ověří stávající data. Když je některý řádek porušuje, skript
-- vypíše varování a omezení zůstane neověřené, dokud se data neopraví.
-- Texty (délky, e-maily, telefony) hlídá jen API: výpočty neovlivňují a
-- starší záznamy mají zůstat čitelné.
-- ---------------------------------------------------------
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN
        SELECT * FROM (VALUES
            -- data událostí, které už nastaly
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
            -- ostatní data (smlouvy, splatnosti)
            ('account_products', 'dates_valid', 'start_date BETWEEN DATE ''1900-01-01'' AND DATE ''2200-12-31''
                                                 AND end_date BETWEEN DATE ''1900-01-01'' AND DATE ''2200-12-31'''),
            ('liabilities',      'dates_valid', 'start_date BETWEEN DATE ''1900-01-01'' AND DATE ''2200-12-31''
                                                 AND maturity_date BETWEEN DATE ''1900-01-01'' AND DATE ''2200-12-31''
                                                 AND fixation_end_date BETWEEN DATE ''1900-01-01'' AND DATE ''2200-12-31''
                                                 AND maturity_date >= start_date AND fixation_end_date >= start_date'),
            ('products',         'dates_valid', 'valid_from BETWEEN DATE ''1900-01-01'' AND DATE ''2200-12-31''
                                                 AND valid_to BETWEEN DATE ''1900-01-01'' AND DATE ''2200-12-31'''),
            -- částky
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

-- Tok druhu, který vstupuje do výpočtu, má kladnou částku: směr určuje druh
-- toku a výpočet bere absolutní hodnotu (API kontroluje totéž).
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

-- Totéž při změně směru druhu toku: druh se zápornými nebo nulovými toky
-- nejde zařadit do výpočtu. Vidí toky všech poradců (SECURITY DEFINER),
-- vrací jen chybu.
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

-- Stávající toky, které pravidlo porušují (triggery je neověří).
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
-- Přímý přístup do databáze (BI) jen k výstupům rpt_*.
-- Pravidla RLS pouštějí poradce k jeho řádkům stejně přes API jako přes
-- vlastní login z BI. Report ale potřebuje jen hotové výstupy rpt_*, které
-- nesou i jména klientů a produktů. Všechny ostatní tabulky (klienti, účty,
-- toky, ocenění, katalogy, číselníky, uložené reporty …) proto dostanou
-- restriktivní pravidlo api_only: řádek je vidět jen přes API (app_backend).
-- Restriktivní pravidlo se k povolujícím přidává podmínkou AND, ta zůstávají
-- beze změny. Mimo aplikaci tak neodchází víc osobních údajů, než report
-- potřebuje, a BI pracuje se stejnými čísly jako aplikace. Přepočty a worker
-- běží pod vlastníkem tabulek, kterého RLS neomezuje.
-- Výběr podle názvu: nová tabulka je pro BI skrytá, dokud se nejmenuje rpt_*.
-- Ověření: check_security.sql (dotaz table_visible_to_bi).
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
-- Statistiky plánovače nesmí prozrazovat cizí data.
-- RLS skryje řádky, ale EXPLAIN ukazuje odhad počtu řádků ze statistik celé
-- tabulky: poradce s přímým přístupem by tak zjistil, jestli se u ostatních
-- často vyskytuje určité příjmení, datum narození nebo jak vysoké částky
-- evidují. U datových sloupců proto statistiky nesbíráme. Zůstávají jen
-- u sloupců v indexech (klíče, podle kterých se hledá a spojuje) a ve
-- sdílených číselnících. Dotazy API jdou přes klíče, výkon to neovlivní.
-- Co zůstává viditelné všem přihlášeným rolím a odstranit nejde: celkový
-- počet řádků tabulek (pg_class.reltuples, pg_stat_user_tables) a rozložení
-- hodnot klíčů (např. kolik řádků připadá na jedno advisor_id).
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
               -- v indexu, ale s citlivým obsahem (soukromé názvy, čísla účtů)
               OR (c.relname, a.attname) IN (('accounts', 'account_number'), ('products', 'isin'),
                                             ('institutions', 'name'), ('buckets', 'name')))
        ORDER BY 1, a.attnum
    LOOP
        IF r.attstattarget IS DISTINCT FROM 0 THEN
            EXECUTE format('ALTER TABLE %s ALTER COLUMN %I SET STATISTICS 0', r.tab, r.col);
        END IF;
        -- Už nasbírané statistiky sám ANALYZE neodstraní; zahodí je změna typu
        -- sloupce na tentýž typ (data se nepřepisují). U sloupců, kde to nejde
        -- (např. vstup generovaného sloupce), staré statistiky zůstanou.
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
