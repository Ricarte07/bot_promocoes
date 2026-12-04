-- Usuário próprio do scraper (scraper_bot), com só o que a coleta usa.
--
-- Hoje o scraper entra no banco com o usuário dono de tudo (postgres). Se essa senha
-- vazar, dá para apagar o banco inteiro. Com este usuário, uma senha vazada só permite
-- o que a coleta faz: gravar ofertas, preços e avisos.
--
-- O que ele pode:
--   ler           produtos_monitorados (os endereços) e categorias
--   ler e gravar  ofertas (inclusive apagar a de um produto sem estoque),
--                 referencias_precos e historico_precos
--   só gravar     eventos_pendentes (põe avisos na fila; não lê nem marca como enviado)
-- O que ele não pode: criar, alterar ou apagar tabelas; mudar a lista de endereços;
-- ler a fila de avisos.
--
-- Como aplicar (no SQL Editor do Supabase):
--   1. Rode este arquivo inteiro. Ele não tem senha e pode rodar de novo sem erro
--      no usuário (as políticas, sim, só podem ser criadas uma vez).
--   2. Num comando SEPARADO, que nunca é salvo no projeto, defina a senha
--      (forte, só letras e números):
--          ALTER ROLE scraper_bot PASSWORD 'a senha';
--   3. No .env da raiz, troque na DATABASE_URL o usuário postgres.<id do projeto> por
--      scraper_bot.<id do projeto> e a senha pela nova. Reinicie o bot.
--   Para desfazer, basta voltar a DATABASE_URL antiga; o usuário pode continuar existindo.
BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'scraper_bot') THEN
        CREATE ROLE scraper_bot LOGIN;
    END IF;
END $$;

GRANT USAGE ON SCHEMA public TO scraper_bot;
GRANT SELECT ON public.produtos_monitorados, public.categorias TO scraper_bot;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.ofertas TO scraper_bot;
GRANT SELECT, INSERT ON public.referencias_precos, public.historico_precos TO scraper_bot;
GRANT INSERT ON public.eventos_pendentes TO scraper_bot;

-- As tabelas têm RLS ligado e nenhuma política pública: sem as políticas abaixo, o
-- usuário enxergaria as tabelas vazias e não conseguiria gravar.
CREATE POLICY scraper_le_produtos ON public.produtos_monitorados
    FOR SELECT TO scraper_bot USING (true);
CREATE POLICY scraper_le_categorias ON public.categorias
    FOR SELECT TO scraper_bot USING (true);
CREATE POLICY scraper_cuida_ofertas ON public.ofertas
    FOR ALL TO scraper_bot USING (true) WITH CHECK (true);
CREATE POLICY scraper_le_referencias ON public.referencias_precos
    FOR SELECT TO scraper_bot USING (true);
CREATE POLICY scraper_grava_referencias ON public.referencias_precos
    FOR INSERT TO scraper_bot WITH CHECK (true);
CREATE POLICY scraper_le_historico ON public.historico_precos
    FOR SELECT TO scraper_bot USING (true);
CREATE POLICY scraper_grava_historico ON public.historico_precos
    FOR INSERT TO scraper_bot WITH CHECK (true);
CREATE POLICY scraper_grava_eventos ON public.eventos_pendentes
    FOR INSERT TO scraper_bot WITH CHECK (true);

COMMIT;
