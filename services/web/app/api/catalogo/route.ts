import { connection } from 'next/server';
import { getCatalog } from '../../../lib/catalog';
import { cabecalhosDaFoto } from '../../../lib/catalog/foto';

export async function GET() {
  // Sem isso o Next leria o banco uma vez no build e serviria aquilo pra sempre.
  await connection();
  const catalog = await getCatalog();
  return Response.json(catalog, {
    status: catalog.error ? 503 : 200,
    headers: cabecalhosDaFoto(catalog),
  });
}
