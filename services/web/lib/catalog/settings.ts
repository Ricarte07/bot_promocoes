import { ReadFailure } from './read-failure';
import type { Catalog } from './types';

type Env = Record<string, string | undefined>;

// Na Vercel (que sempre define VERCEL) o painel é o site público: não pode adivinhar
// a fonte nem usar a senha principal do banco, que escreve e apaga. No computador de
// quem desenvolve, as escolhas automáticas continuam para facilitar.
export function isHosted(env: Env = process.env): boolean {
  return Boolean(env.VERCEL);
}

// De onde o painel lê. Na Vercel, CATALOG_SOURCE=postgres é obrigatório: sem ela, o
// painel cairia no arquivo JSON e mostraria a lista sem preços como se estivesse certa.
export function catalogSource(env: Env = process.env): Catalog['source'] {
  const configured = env.CATALOG_SOURCE || (isHosted(env) ? '' : env.DATABASE_URL ? 'postgres' : 'json');
  if (configured !== 'json' && configured !== 'postgres') {
    throw new ReadFailure('configurar', configured ? 'CATALOG_SOURCE' : 'SEM_CATALOG_SOURCE');
  }
  if (isHosted(env) && configured !== 'postgres') throw new ReadFailure('configurar', 'CATALOG_SOURCE');
  return configured;
}

// A URL do banco para o painel. Na Vercel, só o usuário só-leitura (PANEL_DATABASE_URL,
// sql/003_painel_somente_leitura.sql); sem ela, a leitura falha e o log diz qual falta.
export function panelDatabaseUrl(env: Env = process.env): string {
  if (isHosted(env)) {
    if (!env.PANEL_DATABASE_URL) throw new ReadFailure('configurar', 'SEM_PANEL_DATABASE_URL');
    return env.PANEL_DATABASE_URL;
  }
  const url = env.PANEL_DATABASE_URL || env.DATABASE_URL;
  if (!url) throw new ReadFailure('configurar', 'SEM_URL');
  return url;
}
