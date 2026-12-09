'use client';

import { useEffect, useState } from 'react';
import type { Observation, Product } from '../../lib/catalog/types';
import PriceHistory from './price-history';

type Loaded = { key: string; history: Observation[] } | { key: string; failed: true; errorId: string | null };

// Históricos já baixados nesta página, por produto e por leitura do catálogo: voltar
// a um produto não busca de novo, e "Atualizar dados" (version nova) busca de novo.
const loaded = new Map<string, Observation[]>();

// O histórico vem do servidor só quando o produto é aberto (/api/historico). Produtos
// que já chegam com o histórico (lista do arquivo JSON) não fazem a busca.
export default function ProductHistory({ product, version }: { product: Product; version: string }) {
  const key = `${version}|${product.store}:${product.id}`;
  const [result, setResult] = useState<Loaded | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (product.history || loaded.has(key)) return;
    const controller = new AbortController();
    const query = new URLSearchParams({ loja: product.store, id: product.id });
    fetch(`/api/historico?${query}`, { signal: controller.signal, cache: 'no-store' })
      .then(async (response) => {
        const body = await response.json().catch(() => null);
        if (response.ok && Array.isArray(body?.history)) {
          loaded.set(key, body.history);
          setResult({ key, history: body.history });
        } else if (response.status === 404) {
          setResult({ key, history: [] });
        } else {
          setResult({ key, failed: true, errorId: body?.errorId ?? null });
        }
      })
      .catch(() => {
        // Trocar de produto cancela a busca anterior; isso não é falha.
        if (!controller.signal.aborted) setResult({ key, failed: true, errorId: null });
      });
    return () => controller.abort();
  }, [key, product, attempt]);

  const history = product.history ?? loaded.get(key) ?? (result?.key === key && 'history' in result ? result.history : undefined);
  if (history) return <PriceHistory product={product} history={history} />;

  const failed = result?.key === key && 'failed' in result ? result : null;
  return (
    <section className="history" aria-busy={!failed}>
      <div className="section-heading">
        <div>
          <p className="eyebrow">HISTÓRICO DE PREÇOS</p>
          <h2>{product.label}</h2>
        </div>
      </div>
      {failed ? (
        <div className="empty error" role="alert">
          <h3>Não foi possível carregar o histórico</h3>
          <p>Tente novamente em alguns instantes.</p>
          <button onClick={() => { setResult(null); setAttempt((n) => n + 1); }}>Tentar novamente</button>
          {failed.errorId && <small className="error-id">Código da falha: {failed.errorId}</small>}
        </div>
      ) : (
        <p role="status">Carregando o histórico…</p>
      )}
    </section>
  );
}
