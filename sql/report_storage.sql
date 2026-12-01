-- =========================================================
-- Rozvržení reportů, šablony a hotové reporty (PostgreSQL 13)
-- Aditivní, opakovatelná migrace. Spustit jako vlastník tabulek po security.sql.
-- Nespouští se automaticky při startu API a nemění existující záznamy.
--
-- Aplikační role vyžaduje oprávnění k novým tabulkám.
-- =========================================================
BEGIN;

-- ---------------------------------------------------------
-- Rozvržení reportu klienta (jedno na klienta, upravuje se)
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.client_report_layouts (
    client_id  BIGINT PRIMARY KEY REFERENCES public.clients(id) ON DELETE CASCADE,
    advisor_id BIGINT NOT NULL REFERENCES public.users(id),
    document   JSONB NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    revision   INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS client_report_layouts_advisor_idx
    ON public.client_report_layouts (advisor_id);


-- ---------------------------------------------------------
-- Šablony reportů poradce (opakovaně použitelná rozvržení)
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.report_templates (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    advisor_id BIGINT NOT NULL REFERENCES public.users(id),
    name       TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 150),
    document   JSONB NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    revision   INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS report_templates_advisor_idx
    ON public.report_templates (advisor_id);


-- ---------------------------------------------------------
-- Hotové reporty: neměnný snímek k datu
-- document = použité rozvržení i čísla zkopírovaná z výstupů rpt_*
-- (ty se každou noc přestavují, report na ně proto nesmí odkazovat).
-- Upravit nejde (žádné pravidlo pro UPDATE), chybný report jde smazat;
-- po smazání zůstane záznam v client_report_deletions.
-- advisor_id = komu report patří (při převodu klienta se přepisuje),
-- created_by = kdo ho vytvořil (nemění se).
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.client_reports (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    client_id     BIGINT NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    advisor_id    BIGINT NOT NULL REFERENCES public.users(id),
    created_by    BIGINT NOT NULL REFERENCES public.users(id),
    title         TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    as_of_date    DATE NOT NULL,                  -- k jakému datu jsou čísla
    currency_code CHAR(3) NOT NULL REFERENCES public.currencies(code),
    document      JSONB NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    pdf           BYTEA CHECK (pdf IS NULL OR octet_length(pdf) <= 20 * 1024 * 1024),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS client_reports_client_idx
    ON public.client_reports (client_id, created_at DESC);
CREATE INDEX IF NOT EXISTS client_reports_advisor_idx
    ON public.client_reports (advisor_id);

-- source_data = výstupy rpt_* klienta, které si API při uložení zkopírovalo
-- samo z databáze. document dodává frontend; source_data dokládá, co v tu
-- chvíli spočítala databáze. U starších reportů je NULL.
ALTER TABLE public.client_reports
    ADD COLUMN IF NOT EXISTS source_data JSONB
        CHECK (source_data IS NULL OR jsonb_typeof(source_data) = 'object');

-- Otisk PDF: poradce jím doloží, že soubor předaný klientovi je ten uložený.
ALTER TABLE public.client_reports
    ADD COLUMN IF NOT EXISTS pdf_sha256 TEXT
        GENERATED ALWAYS AS (encode(sha256(pdf), 'hex')) STORED;


-- ---------------------------------------------------------
-- Stopa po smazaných reportech
-- Hotový report jde smazat (chybný záznam) a zmizí i se smazaným klientem.
-- Aby se dalo doložit, že report existoval a kdy byl odstraněn, zapíše se
-- při smazání řádek sem. Neobsahuje osobní údaje, jen identifikátory, data
-- a otisky obsahu. Zapisuje pouze trigger; poradce záznamy jen čte.
-- client_id a advisor_id jsou bez cizího klíče: klient už nemusí existovat.
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.client_report_deletions (
    report_id           BIGINT PRIMARY KEY,
    client_id           BIGINT NOT NULL,
    advisor_id          BIGINT NOT NULL,
    created_by          BIGINT NOT NULL,
    as_of_date          DATE NOT NULL,
    currency_code       CHAR(3) NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL,
    document_sha256     TEXT NOT NULL,
    pdf_sha256          TEXT,
    deleted_at          TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    deleted_by          BIGINT,                 -- NULL = správce databáze
    deleted_with_client BOOLEAN NOT NULL
);
CREATE INDEX IF NOT EXISTS client_report_deletions_advisor_idx
    ON public.client_report_deletions (advisor_id, deleted_at DESC);

CREATE OR REPLACE FUNCTION public.client_report_deleted() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    INSERT INTO public.client_report_deletions (
        report_id, client_id, advisor_id, created_by, as_of_date, currency_code, created_at,
        document_sha256, pdf_sha256, deleted_by, deleted_with_client)
    VALUES (
        OLD.id, OLD.client_id, OLD.advisor_id, OLD.created_by, OLD.as_of_date, OLD.currency_code,
        OLD.created_at,
        encode(sha256(convert_to(OLD.document::text, 'UTF8')), 'hex'),
        encode(sha256(OLD.pdf), 'hex'),
        public.current_advisor_id(),
        NOT EXISTS (SELECT 1 FROM public.clients c WHERE c.id = OLD.client_id))
    ON CONFLICT (report_id) DO NOTHING;
    RETURN OLD;
END $$;

DROP TRIGGER IF EXISTS client_report_deleted ON public.client_reports;
CREATE TRIGGER client_report_deleted BEFORE DELETE ON public.client_reports
    FOR EACH ROW EXECUTE FUNCTION public.client_report_deleted();


-- ---------------------------------------------------------
-- RLS
-- ---------------------------------------------------------
ALTER TABLE public.client_report_layouts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.report_templates      ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.client_reports        ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.client_report_deletions ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS layout_own ON public.client_report_layouts;
CREATE POLICY layout_own ON public.client_report_layouts FOR ALL
    USING (advisor_id = (SELECT public.current_advisor_id()))
    WITH CHECK (advisor_id = (SELECT public.current_advisor_id()) AND EXISTS (
        SELECT 1 FROM public.clients c
        WHERE c.id = client_report_layouts.client_id
          AND c.advisor_id = client_report_layouts.advisor_id));

DROP POLICY IF EXISTS template_own ON public.report_templates;
CREATE POLICY template_own ON public.report_templates FOR ALL
    USING (advisor_id = (SELECT public.current_advisor_id()))
    WITH CHECK (advisor_id = (SELECT public.current_advisor_id()));

DROP POLICY IF EXISTS client_reports_read ON public.client_reports;
CREATE POLICY client_reports_read ON public.client_reports FOR SELECT
    USING (advisor_id = (SELECT public.current_advisor_id()));

DROP POLICY IF EXISTS client_reports_insert ON public.client_reports;
CREATE POLICY client_reports_insert ON public.client_reports FOR INSERT
    WITH CHECK (advisor_id = (SELECT public.current_advisor_id())
        AND created_by = (SELECT public.current_advisor_id())
        AND EXISTS (SELECT 1 FROM public.clients c
                    WHERE c.id = client_reports.client_id
                      AND c.advisor_id = client_reports.advisor_id));

DROP POLICY IF EXISTS client_reports_delete ON public.client_reports;
CREATE POLICY client_reports_delete ON public.client_reports FOR DELETE
    USING (advisor_id = (SELECT public.current_advisor_id()));

-- Jen čtení; žádné pravidlo pro zápis, řádky vkládá trigger s právy vlastníka.
DROP POLICY IF EXISTS report_deletions_read ON public.client_report_deletions;
CREATE POLICY report_deletions_read ON public.client_report_deletions FOR SELECT
    USING (advisor_id = (SELECT public.current_advisor_id()));


-- ---------------------------------------------------------
-- Vlastníka mění jen správce (převod klienta)
-- ---------------------------------------------------------
DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['client_report_layouts', 'report_templates', 'client_reports'] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS keep_advisor_id ON public.%I', t);
        EXECUTE format('CREATE TRIGGER keep_advisor_id BEFORE UPDATE OF advisor_id
                        ON public.%I FOR EACH ROW EXECUTE FUNCTION public.keep_advisor_id()', t);
    END LOOP;
END $$;

COMMIT;
