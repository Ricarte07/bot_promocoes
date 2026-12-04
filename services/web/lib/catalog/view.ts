import { formatShortDate, formatTime } from '../products/format';
import type { Catalog } from './types';

// O que o painel mostra, decidido longe do React para poder ser testado.
// - falha: nada foi lido e não há dados anteriores; nenhum número nem horário na tela.
// - vazio: a leitura deu certo, mas o banco ainda não tem produtos.
// - dados: produtos para mostrar; se a última atualização falhou, são os da leitura
//   anterior, e refreshFailedAt diz quando a tentativa falhou.
export type CatalogView =
  | { kind: 'falha'; errorId: string | null }
  | { kind: 'vazio'; checkedAt: string }
  | { kind: 'dados'; catalog: Catalog; refreshFailedAt: string | null };

// lastGood: a última leitura que deu certo nesta página (antes da atual).
export function catalogView(current: Catalog, lastGood: Catalog | null): CatalogView {
  if (current.error) {
    if (lastGood && !lastGood.error && lastGood.products.length) {
      return { kind: 'dados', catalog: lastGood, refreshFailedAt: current.loadedAt };
    }
    return { kind: 'falha', errorId: current.errorId };
  }
  if (!current.products.length) return { kind: 'vazio', checkedAt: current.loadedAt };
  return { kind: 'dados', catalog: current, refreshFailedAt: null };
}

// "12:58" no mesmo dia de reference (horário de Brasília); "01/12 às 12:58" em outro dia.
// Só a hora enganaria quem olha: o bot pode ter coletado pela última vez há três dias.
export function formatMoment(value: string, reference: string): string {
  const time = formatTime(value);
  return formatShortDate(value) === formatShortDate(reference) ? time : `${formatShortDate(value)} às ${time}`;
}

// A linha de horário abaixo do botão de atualizar; null quando não há o que afirmar.
export function timeLine(view: CatalogView): string | null {
  if (view.kind === 'falha') return null;
  if (view.kind === 'vazio') return `Consultado às ${formatTime(view.checkedAt)}`;
  const { catalog, refreshFailedAt } = view;
  const reference = refreshFailedAt ?? catalog.loadedAt;
  const consulted = refreshFailedAt
    ? `Mostrando dados de ${formatMoment(catalog.loadedAt, reference)}; a atualização das ${formatTime(refreshFailedAt)} falhou`
    : `Consultado às ${formatTime(catalog.loadedAt)}`;
  const collected = catalog.lastCollection
    ? ` · Última coleta do bot: ${formatMoment(catalog.lastCollection, reference)}`
    : '';
  return consulted + collected;
}
