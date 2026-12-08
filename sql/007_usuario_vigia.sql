-- Usuário do vigia externo (.github/workflows/vigia.yml, docs/alerta.md).
--
-- O vigia só precisa saber a hora da última coleta: lê public.ofertas e nada
-- mais, sempre em modo só-leitura. Fica separado do painel_leitura para que o
-- segredo do GitHub não seja a mesma senha usada pela Vercel.
--
-- Como aplicar (no SQL Editor do Supabase):
--   1. Rode este arquivo inteiro. Pode rodar de novo sem erro.
--   2. Num comando SEPARADO, que nunca é salvo no projeto, defina a senha
--      (forte, só letras e números):
--          ALTER ROLE vigia_leitura PASSWORD 'a senha';
--   3. No GitHub, segredo VIGIA_DATABASE_URL:
--      postgresql://vigia_leitura.<id do projeto>:<senha>@<host do pooler>:5432/postgres?sslmode=verify-full
BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'vigia_leitura') THEN
        CREATE ROLE vigia_leitura LOGIN;
    END IF;
END $$;

ALTER ROLE vigia_leitura SET default_transaction_read_only = on;
GRANT USAGE ON SCHEMA public TO vigia_leitura;
GRANT SELECT ON public.ofertas TO vigia_leitura;

DROP POLICY IF EXISTS vigia_le_ofertas ON public.ofertas;
CREATE POLICY vigia_le_ofertas ON public.ofertas
    FOR SELECT TO vigia_leitura USING (true);

COMMIT;
