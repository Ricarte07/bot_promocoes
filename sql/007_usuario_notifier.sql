-- Usuário próprio do notifier (notifier_bot), com só o que a leitura da fila usa.
--
-- Com NOTIFIER_FONTE=postgres, o notifier lê os avisos de eventos_pendentes, que o
-- scraper grava na mesma transação da oferta. O scraper_bot só põe avisos na fila;
-- este usuário só tira: lê, reserva e marca como enviado (ou adiado).
--
-- O que ele pode:
--   ler e atualizar  eventos_pendentes (reservar, marcar como enviado, guardar o erro)
-- O que ele não pode: criar ou apagar avisos; ler ofertas, preços, histórico ou a
-- lista de endereços; criar, alterar ou apagar tabelas.
--
-- Como aplicar (no SQL Editor do Supabase):
--   1. Rode este arquivo inteiro. Ele não tem senha e pode rodar de novo sem erro.
--   2. Num comando SEPARADO, que nunca é salvo no projeto, defina a senha
--      (forte, só letras e números):
--          ALTER ROLE notifier_bot PASSWORD 'a senha';
--   3. No .env da raiz, preencha NOTIFIER_DATABASE_URL com o usuário
--      notifier_bot.<id do projeto>, a senha nova e o mesmo host e certificado da
--      DATABASE_URL. Nada muda até NOTIFIER_FONTE=postgres (veja docs/banco.md).
--   Para desfazer, basta voltar NOTIFIER_FONTE=redis; o usuário pode continuar existindo.
BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'notifier_bot') THEN
        CREATE ROLE notifier_bot LOGIN;
    END IF;
END $$;

GRANT USAGE ON SCHEMA public TO notifier_bot;
GRANT SELECT, UPDATE ON public.eventos_pendentes TO notifier_bot;

-- A tabela tem RLS ligado e nenhuma política pública: sem as políticas abaixo, o
-- usuário enxergaria a fila vazia. A reserva (FOR UPDATE) usa as duas.
DROP POLICY IF EXISTS notifier_le_eventos ON public.eventos_pendentes;
CREATE POLICY notifier_le_eventos ON public.eventos_pendentes
    FOR SELECT TO notifier_bot USING (true);
DROP POLICY IF EXISTS notifier_marca_eventos ON public.eventos_pendentes;
CREATE POLICY notifier_marca_eventos ON public.eventos_pendentes
    FOR UPDATE TO notifier_bot USING (true) WITH CHECK (true);

COMMIT;
