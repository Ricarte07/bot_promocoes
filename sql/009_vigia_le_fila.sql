-- O vigia externo também confere se o notifier está tirando avisos da fila.
--
-- Com a fila no Postgres (NOTIFIER_FONTE=postgres), um notifier parado não aparece
-- na hora da última coleta: o scraper segue gravando avisos em eventos_pendentes
-- e ninguém os manda. O vigia (services/scraper/interfaces/vigia.py) conta os que
-- esperam há tempo demais, e para isso precisa ler a fila.
--
-- Ele vê só as colunas criado_em e enviado_em: nada do conteúdo dos avisos
-- (payload), do erro nem das reservas. Continua só-leitura (sql/007).
--
-- Como aplicar (no SQL Editor do Supabase), depois do sql/007_usuario_vigia.sql:
--   Rode este arquivo inteiro. Pode rodar de novo sem erro. Não há senha nova.
--   Sem ele, o vigia segue conferindo a coleta e só avisa no log que não lê a fila.
BEGIN;

GRANT SELECT (criado_em, enviado_em) ON public.eventos_pendentes TO vigia_leitura;

-- A tabela tem RLS ligado e nenhuma política pública: sem esta, a fila pareceria vazia.
DROP POLICY IF EXISTS vigia_le_eventos ON public.eventos_pendentes;
CREATE POLICY vigia_le_eventos ON public.eventos_pendentes
    FOR SELECT TO vigia_leitura USING (true);

COMMIT;
