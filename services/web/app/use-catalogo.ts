'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import type { Catalog } from '../lib/catalog/types';
import { catalogoComFalha, lerResposta } from '../lib/catalog/foto';

// Com a página aberta, a lista é buscada de novo depois deste tempo. O bot grava
// a cada rodada (~10 min), então 5 min mantém a tela no máximo uma rodada atrás.
const ATUALIZAR_A_CADA_MS = 5 * 60_000;

async function buscar(): Promise<Catalog> {
  try {
    const resposta = await fetch('/api/catalogo', { cache: 'no-store' });
    return lerResposta(await resposta.json());
  } catch {
    return catalogoComFalha();
  }
}

// Busca a lista em /api/catalogo ao abrir, ao clicar em atualizar e sozinho a cada
// 5 min, mas só com a aba à vista: uma aba esquecida não fica pedindo dados.
export function useCatalogo() {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [pending, setPending] = useState(true);
  // Hora (deste navegador) da última busca. Não dá pra usar loadedAt: a foto da CDN
  // pode ter alguns minutos e a tela ficaria buscando de novo sem parar.
  const buscadoEm = useRef(0);
  const emAndamento = useRef(false);

  const atualizar = useCallback(async () => {
    if (emAndamento.current) return;
    emAndamento.current = true;
    setPending(true);
    const novo = await buscar();
    buscadoEm.current = Date.now();
    emAndamento.current = false;
    setCatalog(novo);
    setPending(false);
  }, []);

  useEffect(() => {
    // Primeira busca ao abrir a página.
    void atualizar();
    const talvezAtualizar = () => {
      if (document.visibilityState === 'visible' && Date.now() - buscadoEm.current >= ATUALIZAR_A_CADA_MS) {
        void atualizar();
      }
    };
    const id = setInterval(talvezAtualizar, 30_000);
    document.addEventListener('visibilitychange', talvezAtualizar);
    return () => {
      clearInterval(id);
      document.removeEventListener('visibilitychange', talvezAtualizar);
    };
  }, [atualizar]);

  return { catalog, pending, atualizar };
}
