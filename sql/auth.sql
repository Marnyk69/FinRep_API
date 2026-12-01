-- Nové přihlašovací tabulky. Lze spustit i tam, kde již byly vytvořeny.
-- Bez výchozích hesel; každému uživateli vložit jeho Argon2 hash.
CREATE TABLE IF NOT EXISTS public.user_credentials (
    user_id BIGINT PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
    password_hash TEXT NOT NULL,
    password_changed_at timestamptz NOT NULL DEFAULT now(),
    failed_attempts SMALLINT NOT NULL DEFAULT 0,
    locked_until timestamptz,
    last_login_at timestamptz,
    totp_secret_encrypted TEXT,
    totp_enabled_at timestamptz,
    totp_last_step BIGINT,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.user_sessions (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Zneplatnění relací při změně hesla nebo druhého faktoru.
CREATE INDEX IF NOT EXISTS user_sessions_user_id_idx ON public.user_sessions (user_id);

