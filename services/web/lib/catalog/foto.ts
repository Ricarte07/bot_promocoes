import type { Catalog } from './types';

// A "foto" da lista: a resposta de /api/catalogo fica guardada na CDN da Vercel por
// 60 s, então o banco é lido no máximo uma vez por minuto, não importa quantas
// pessoas abram o painel. Passado o minuto, a CDN ainda entrega a foto anterior por
// até 4 min enquanto busca uma nova em segundo plano, e ninguém espera o banco.
export const FOTO_SEGUNDOS = 60;
export const FOTO_VELHA_SEGUNDOS = 240;

// Cabeçalhos da resposta. Leitura que falhou nunca vai pra CDN: senão o erro
// ficaria na tela de todo mundo pelo minuto seguinte.
export function cabecalhosDaFoto(catalog: Catalog): Record<string, string> {
  if (catalog.error) return { 'Cache-Control': 'no-store' };
  return {
    // O navegador sempre pergunta de novo; quem guarda é a CDN.
    'Cache-Control': 'public, max-age=0, must-revalidate',
    'Vercel-CDN-Cache-Control': `max-age=${FOTO_SEGUNDOS}, stale-while-revalidate=${FOTO_VELHA_SEGUNDOS}`,
  };
}

// Erro de rede ou resposta estranha vira uma leitura com falha, no mesmo formato
// que o servidor devolve, pra tela tratar tudo do mesmo jeito.
export function catalogoComFalha(agora = new Date()): Catalog {
  return {
    products: [],
    source: 'postgres',
    error: true,
    loadedAt: agora.toISOString(),
    lastCollection: null,
    errorId: null,
  };
}

export function lerResposta(corpo: unknown, agora = new Date()): Catalog {
  const c = corpo as Partial<Catalog> | null;
  if (!c || typeof c !== 'object' || !Array.isArray(c.products) || typeof c.loadedAt !== 'string' || typeof c.error !== 'boolean') {
    return catalogoComFalha(agora);
  }
  return c as Catalog;
}
