-- =========================================================
-- Report layouts, templates and saved reports (PostgreSQL 13).
-- Run as the table owner after security.sql; safe to rerun.
-- =========================================================
BEGIN;

-- ---------------------------------------------------------
-- Report layout of a client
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
-- Report templates of an advisor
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
-- Saved reports: immutable snapshots
-- ---------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.client_reports (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    client_id     BIGINT NOT NULL REFERENCES public.clients(id) ON DELETE CASCADE,
    advisor_id    BIGINT NOT NULL REFERENCES public.users(id),
    created_by    BIGINT NOT NULL REFERENCES public.users(id),
    title         TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
    as_of_date    DATE NOT NULL,
    currency_code CHAR(3) NOT NULL REFERENCES public.currencies(code),
    document      JSONB NOT NULL CHECK (jsonb_typeof(document) = 'object'),
    pdf           BYTEA CHECK (pdf IS NULL OR octet_length(pdf) <= 20 * 1024 * 1024),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS client_reports_client_idx
    ON public.client_reports (client_id, created_at DESC);
CREATE INDEX IF NOT EXISTS client_reports_advisor_idx
    ON public.client_reports (advisor_id);

ALTER TABLE public.client_reports
    ADD COLUMN IF NOT EXISTS source_data JSONB
        CHECK (source_data IS NULL OR jsonb_typeof(source_data) = 'object');

ALTER TABLE public.client_reports
    ADD COLUMN IF NOT EXISTS pdf_sha256 TEXT
        GENERATED ALWAYS AS (encode(sha256(pdf), 'hex')) STORED;


-- ---------------------------------------------------------
-- Record of deleted reports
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
    deleted_by          BIGINT,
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
-- Row level security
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

DROP POLICY IF EXISTS report_deletions_read ON public.client_report_deletions;
CREATE POLICY report_deletions_read ON public.client_report_deletions FOR SELECT
    USING (advisor_id = (SELECT public.current_advisor_id()));


-- ---------------------------------------------------------
-- Only the owner can change the advisor of a row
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
