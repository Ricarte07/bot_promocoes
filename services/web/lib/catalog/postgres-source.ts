import { Client, type ClientConfig } from 'pg';
import { mapProduct } from './map-product';
import type { Row } from './map-product';
import { inStage } from './read-failure';
import { panelDatabaseUrl } from './settings';
import type { DiscountOrigin, Observation, Product } from './types';

const ORIGINS: DiscountOrigin[] = ['referencia', 'menor_30_dias', 'preco_de_loja'];

// O painel lê o banco direto, com o driver pg (antes chamava o Python do scraper,
// que não existe numa hospedagem como a Vercel). Só leitura: não inicia coleta.
// As datas saem como texto ISO em UTC, iguais no servidor e no navegador.
const ISO = (coluna: string) => `to_char(${coluna} AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')`;

const OFFERS_SQL = `
SELECT loja,produto_id,nome,url,preco_atual,preco_final,preco_de,preco_referencia,
       cupom_codigo,cupom_desconto_percentual,em_promocao,base_desconto,desconto_percentual,
       ${ISO('atualizada_em')} AS atualizada_em
  FROM public.ofertas ORDER BY loja,produto_id`;

// O histórico de UM produto: a primeira linha, cada mudança de preço e a mais recente.
// O scraper já grava só mudanças (também de cupom e "de"); a consulta descarta as
// que não mudam o preço do gráfico. Usa o índice historico_produto_data_idx.
const HISTORY_SQL = `
SELECT loja,produto_id,preco,${ISO('coletado_em')} AS coletado_em FROM (
  SELECT loja,produto_id,preco,coletado_em,id,
         lag(preco) OVER w AS anterior,
         lead(id) OVER w AS seguinte
  FROM public.historico_precos
  WHERE loja = $1 AND produto_id = $2
  WINDOW w AS (ORDER BY coletado_em,id)
) h
WHERE anterior IS DISTINCT FROM preco OR seguinte IS NULL
ORDER BY h.coletado_em,h.id`;

// O preço e a última visita, para levar a linha do gráfico até hoje.
const LAST_VISIT_SQL = `
SELECT preco_atual,${ISO('atualizada_em')} AS atualizada_em
  FROM public.ofertas WHERE loja = $1 AND produto_id = $2`;

const LOCAL_HOSTS = ['localhost', '127.0.0.1', '::1'];

// Qualquer outro parâmetro (host, ssl...) pode mudar o destino ou desligar o TLS no pg.
const ALLOWED_PARAMS = ['sslmode', 'sslrootcert', 'application_name', 'connect_timeout'];

// Mesmas regras de conexão do scraper (infrastructure/persistencia/postgres.py):
// banco remoto só com SSL, sessão só-leitura, tempo limite e keepalive.
export function connectionConfig(url: string): ClientConfig {
  const parsed = new URL(url);
  const host = parsed.hostname.replace(/^\[|\]$/g, '');
  if (!host) throw new Error('A URL do PostgreSQL precisa informar o host');
  if ([...parsed.searchParams.keys()].some((name) => !ALLOWED_PARAMS.includes(name))) {
    throw new Error('A URL do PostgreSQL tem parâmetro não permitido');
  }
  const remote = !LOCAL_HOSTS.includes(host);
  const sslmode = parsed.searchParams.get('sslmode');
  if (remote && sslmode && !['require', 'verify-ca', 'verify-full'].includes(sslmode)) {
    throw new Error('PostgreSQL remoto exige SSL');
  }
  // Quem decide o SSL é a opção abaixo; se o sslmode ficasse na URL, o pg o usaria por cima dela.
  parsed.searchParams.delete('sslmode');
  return {
    connectionString: parsed.toString(),
    // O certificado do servidor é verificado. O do Supabase é assinado pela autoridade
    // do próprio Supabase, que não está na lista padrão do Node: o conteúdo dela vem de
    // DATABASE_CA, ou o arquivo vem do sslrootcert na URL (que o pg usa no lugar desta opção).
    ssl: remote ? { ca: process.env.DATABASE_CA, rejectUnauthorized: true } : false,
    connectionTimeoutMillis: 5000,
    statement_timeout: 8000,
    query_timeout: 10000,
    // Uma conexão derrubada em silêncio pelo servidor cai com erro em vez de travar a página.
    keepAlive: true,
    keepAliveInitialDelayMillis: 30000,
    options: '-c default_transaction_read_only=on',
  };
}

type DatabaseRows = {
  offers: Row[];
  // Sem histórico, cada produto fica com history undefined (carregado sob demanda).
  history?: Row[];
};

export function mapDatabaseProducts(data: DatabaseRows): Product[] {
  // Agrupa o histórico uma vez por produto, em vez de filtrar a lista inteira
  // para cada oferta. A ordem cronológica da consulta é preservada.
  const historyByProduct = new Map<string, Observation[]>();
  for (const observation of data.history ?? []) {
    const key = `${observation.loja}:${observation.produto_id}`;
    let points = historyByProduct.get(key);
    if (!points) historyByProduct.set(key, (points = []));
    points.push({ price: Number(observation.preco), date: observation.coletado_em });
  }

  return data.offers.map((row) => {
    const product = mapProduct(row);
    product.id = row.produto_id;
    product.label = row.nome || product.label;
    product.price = Number(row.preco_atual);
    product.reference = Number(row.preco_referencia);
    product.listPrice = row.preco_de == null ? null : Number(row.preco_de);
    product.updated = row.atualizada_em;
    product.coupon = row.cupom_codigo || null;
    product.couponDiscount = row.cupom_desconto_percentual == null ? null : Number(row.cupom_desconto_percentual);
    product.finalPrice = Number(row.preco_final);
    // Veredito do bot, gravado pelo scraper: o painel exibe, não recalcula.
    product.onSale = String(row.em_promocao) === 'true';
    product.discountOrigin = ORIGINS.includes(row.base_desconto as DiscountOrigin)
      ? (row.base_desconto as DiscountOrigin) : null;
    product.botDiscount = row.desconto_percentual == null ? null : Number(row.desconto_percentual);

    product.history = data.history
      ? closeAtLastVisit(historyByProduct.get(`${product.store}:${product.id}`) ?? [], product.price, row.atualizada_em)
      : undefined;

    return product;
  });
}

// O histórico guarda mudanças, não coletas: a última linha é a última mudança.
// Um ponto em atualizada_em (a última vez que o scraper viu o produto) leva a
// linha do gráfico até hoje com o preço que continua valendo.
export function closeAtLastVisit(
  history: Observation[],
  price: number | null,
  lastVisit: string | null | undefined,
): Observation[] {
  const last = history.at(-1);
  if (!last || price == null || !lastVisit) return history;
  const visit = Date.parse(lastVisit);
  if (Number.isNaN(visit) || visit <= Date.parse(last.date)) return history;
  return [...history, { price, date: lastVisit }];
}

// O que a leitura usa do cliente do pg; os testes trocam por um cliente falso.
export type DatabaseClient = {
  connect(): Promise<unknown>;
  query(sql: string, params?: unknown[]): Promise<{ rows: Row[] }>;
  end(): Promise<unknown>;
};

export async function readPostgresProducts(
  createClient: (config: ClientConfig) => DatabaseClient = (config) => new Client(config),
): Promise<Product[]> {
  const client = await inStage('configurar', () => createClient(connectionConfig(panelDatabaseUrl())));
  await inStage('conectar', () => client.connect());
  try {
    // Só a lista: o histórico (um terço do peso da página) vem quando o produto é aberto.
    const offers = await inStage('ler_ofertas', () => client.query(OFFERS_SQL));
    return await inStage('montar_lista', () => mapDatabaseProducts({ offers: offers.rows }));
  } finally {
    // Fechar a conexão não pode esconder o erro da leitura.
    await client.end().catch(() => undefined);
  }
}

// Loja e código como o scraper grava: nada além disso chega à consulta.
export function validProductKey(store: unknown, id: unknown): store is string {
  return typeof store === 'string' && /^[a-z][a-z0-9_-]{0,31}$/.test(store)
    && typeof id === 'string' && /^[A-Za-z0-9_.-]{1,80}$/.test(id);
}

// O histórico de um produto, já fechado na última visita do bot. null quando o produto
// não está no banco.
export async function readProductHistory(
  store: string,
  id: string,
  createClient: (config: ClientConfig) => DatabaseClient = (config) => new Client(config),
): Promise<Observation[] | null> {
  const client = await inStage('configurar', () => createClient(connectionConfig(panelDatabaseUrl())));
  await inStage('conectar', () => client.connect());
  try {
    // A última visita e o histórico saem da mesma "foto" do banco.
    await inStage('conectar', () => client.query('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY'));
    const offer = await inStage('ler_ofertas', () => client.query(LAST_VISIT_SQL, [store, id]));
    const history = await inStage('ler_historico', () => client.query(HISTORY_SQL, [store, id]));
    await inStage('ler_historico', () => client.query('COMMIT'));
    const row = offer.rows[0];
    if (!row) return null;
    const points = history.rows.map((h) => ({ price: Number(h.preco), date: h.coletado_em }));
    return closeAtLastVisit(points, Number(row.preco_atual), row.atualizada_em);
  } finally {
    await client.end().catch(() => undefined);
  }
}
