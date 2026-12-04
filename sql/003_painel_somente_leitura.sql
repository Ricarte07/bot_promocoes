-- Usuário só-leitura para o painel web (painel_leitura).
--
-- Com este usuário, o banco recusa qualquer escrita vinda do painel, mesmo que alguém
-- desligue a opção de "só leitura" da sessão. Ele lê só ofertas e histórico de preços.
--
-- Como aplicar (no SQL Editor do Supabase, ou no psql do Postgres local):
--   1. Rode este arquivo inteiro. Ele não tem senha e pode rodar de novo sem erro
--      no usuário (as políticas, sim, só podem ser criadas uma vez).
--   2. Num comando SEPARADO, que nunca é salvo no projeto, defina a senha
--      (forte, só letras e números):
--          ALTER ROLE painel_leitura PASSWORD 'a senha';
--   3. Aponte a PANEL_DATABASE_URL (no .env da raiz e na Vercel) para este usuário. No
--      Supabase, pelo Session pooler, o usuário fica painel_leitura.<id do projeto>.
BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'painel_leitura') THEN
        CREATE ROLE painel_leitura LOGIN;
    END IF;
END $$;
ALTER ROLE painel_leitura SET default_transaction_read_only = on;

GRANT USAGE ON SCHEMA public TO painel_leitura;
GRANT SELECT ON public.ofertas, public.historico_precos TO painel_leitura;

-- As tabelas têm RLS ligado e nenhuma política pública: sem estas duas
-- políticas, o usuário enxergaria as tabelas vazias.
CREATE POLICY painel_le_ofertas ON public.ofertas
    FOR SELECT TO painel_leitura USING (true);
CREATE POLICY painel_le_historico ON public.historico_precos
    FOR SELECT TO painel_leitura USING (true);

COMMIT;
