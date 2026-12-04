import { randomUUID } from 'node:crypto';
import { loadProjectEnv } from './catalog/env';
import { readJsonProducts } from './catalog/json-source';
import { readPostgresProducts } from './catalog/postgres-source';
import { errorCode, inStage, ReadFailure } from './catalog/read-failure';
import type { Catalog, Product } from './catalog/types';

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
    const configured = process.env.CATALOG_SOURCE || (process.env.DATABASE_URL ? 'postgres' : 'json');
    source = configured === 'json' ? 'json' : 'postgres';
    if (!['json', 'postgres'].includes(configured)) throw new ReadFailure('configurar', 'CATALOG_SOURCE');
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
