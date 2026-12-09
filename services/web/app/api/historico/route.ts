import type { NextRequest } from 'next/server';
import { getProductHistory } from '../../../lib/catalog';

// GET /api/historico?loja=kabum&id=123: o histórico de preços de um produto.
// O painel chama quando o produto é aberto, em vez de baixar o de todos na página.
const STATUS = { ok: 200, invalido: 400, nao_encontrado: 404, falha: 503 } as const;

export async function GET(request: NextRequest) {
  const params = request.nextUrl.searchParams;
  const result = await getProductHistory(params.get('loja'), params.get('id'));
  return Response.json(result, {
    status: STATUS[result.status],
    // Dados de preço mudam a cada rodada do bot: nada de guardar no navegador.
    headers: { 'Cache-Control': 'no-store' },
  });
}
