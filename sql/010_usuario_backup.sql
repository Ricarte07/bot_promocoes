-- Usuário só-leitura para o backup diário (serviço "backup" do docker-compose.yml).
--
-- Ele lê todas as tabelas do schema public, inclusive as com RLS (uma política de
-- leitura por tabela), e não altera nada. Rode de novo depois de criar uma tabela
-- nova, para ela entrar no backup.
--
-- Como aplicar (no SQL Editor do Supabase):
--   1. Rode este arquivo inteiro. Ele não tem senha e pode rodar de novo sem erro.
--   2. Num comando SEPARADO, defina a senha (forte, só letras e números):
--          ALTER ROLE backup_leitura PASSWORD 'a senha';
--   3. No .env da raiz, preencha BACKUP_DATABASE_URL com backup_leitura.<id do projeto>,
--      a senha e o mesmo host e certificado da DATABASE_URL.
BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'backup_leitura') THEN
        CREATE ROLE backup_leitura LOGIN;
    END IF;
END $$;

ALTER ROLE backup_leitura SET default_transaction_read_only = on;
GRANT USAGE ON SCHEMA public TO backup_leitura;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO backup_leitura;
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO backup_leitura;

DO $$
DECLARE
    tabela text;
BEGIN
    FOR tabela IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND rowsecurity LOOP
        EXECUTE format('DROP POLICY IF EXISTS backup_le_tudo ON public.%I', tabela);
        EXECUTE format('CREATE POLICY backup_le_tudo ON public.%I FOR SELECT TO backup_leitura USING (true)', tabela);
    END LOOP;
END $$;

COMMIT;
