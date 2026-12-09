import { randomUUID } from 'node:crypto';
import { loadProjectEnv } from './catalog/env';
import { readJsonProducts } from './catalog/json-source';
import { readPostgresProducts, readProductHistory, validProductKey } from './catalog/postgres-source';
import { errorCode, inStage, ReadFailure } from './catalog/read-failure';
import { catalogSource } from './catalog/settings';
import type { Catalog, Observation, Product } from './catalog/types';

export type { Catalog, Product, Observation } from './catalog/types';

// Strategy: as duas fontes seguem o mesmo contrato de leitura.
const productSources: Record<Catalog['source'], () => Promise<Product[]>> = {
  json: () => inStage('ler_arquivo', readJsonProducts),
  postgres: () => readPostgresProducts(),
};

// A visita mais recente do bot entre os produtos; null quando nenhum tem data.
export function latestCollection(products: Product[]): string | null {
  let latest: string | null = null;
  let latestTime = -Infinity;
  for (const product of products) {
    const time = product.updated ? Date.parse(product.updated) : NaN;
    if (time > latestTime) {
      latestTime = time;
      latest = product.updated;
    }
  }
  return latest;
}

// Uma linha por leitura no log do servidor (o log da Vercel): etapa, código e duração.
// Nunca a URL, o usuário ou a mensagem do erro.
function logRead(fields: Record<string, string | number>) {
  const line = JSON.stringify({ evento: 'catalogo', ...fields });
  if (fields.resultado === 'falha') console.error(line);
  else console.info(line);
}

// Facade: a página só precisa chamar esta função, sem conhecer as fontes.
export async function getCatalog(): Promise<Catalog> {
  const id = randomUUID().slice(0, 8);
  const started = performance.now();
  let source: Catalog['source'] = 'postgres';
  try {
    await inStage('configurar', loadProjectEnv);
    source = catalogSource();
    const products = await productSources[source]();
    const ms = Math.round(performance.now() - started);
    logRead({ id, fonte: source, resultado: 'ok', produtos: products.length, ms });
    return {
      products,
      source,
      error: false,
      loadedAt: new Date().toISOString(),
      lastCollection: latestCollection(products),
      errorId: null,
    };
  } catch (error) {
    const failure = error instanceof ReadFailure ? error : new ReadFailure('configurar', errorCode(error));
    const ms = Math.round(performance.now() - started);
    logRead({ id, fonte: source, resultado: 'falha', etapa: failure.stage, codigo: failure.code, ms });
    // Nenhum dado nem hora de coleta: o painel não pode afirmar o que não leu.
    return {
      products: [],
      source,
      error: true,
      loadedAt: new Date().toISOString(),
      lastCollection: null,
      errorId: id,
    };
  }
}

// O que /api/historico devolve: os pontos do gráfico, ou o motivo de não ter.
export type HistoryResult =
  | { status: 'ok'; history: Observation[] }
  | { status: 'invalido' | 'nao_encontrado' }
  | { status: 'falha'; errorId: string };

// O histórico de um produto, lido só quando ele é aberto no painel.
export async function getProductHistory(
  store: unknown,
  id: unknown,
  read: typeof readProductHistory = readProductHistory,
): Promise<HistoryResult> {
  if (!validProductKey(store, id)) return { status: 'invalido' };
  const logId = randomUUID().slice(0, 8);
  const started = performance.now();
  try {
    await inStage('configurar', loadProjectEnv);
    // A lista do arquivo JSON já vem com o histórico (vazio); só o banco tem o que ler.
    if (catalogSource() !== 'postgres') return { status: 'nao_encontrado' };
    const history = await read(store, id as string);
    const ms = Math.round(performance.now() - started);
    logRead({ id: logId, leitura: 'historico', resultado: 'ok', pontos: history?.length ?? 0, ms });
    return history ? { status: 'ok', history } : { status: 'nao_encontrado' };
  } catch (error) {
    const failure = error instanceof ReadFailure ? error : new ReadFailure('configurar', errorCode(error));
    const ms = Math.round(performance.now() - started);
    logRead({ id: logId, leitura: 'historico', resultado: 'falha', etapa: failure.stage, codigo: failure.code, ms });
    return { status: 'falha', errorId: logId };
  }
}
