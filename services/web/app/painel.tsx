'use client';

import Brand from './brand';
import Dashboard from './dashboard';
import { useCatalogo } from './use-catalogo';

export default function Painel() {
  const { catalog, pending, atualizar } = useCatalogo();
  if (!catalog) {
    return (
      <main className="loading" role="status">
        <span className="brand">
          <Brand />
        </span>
        <h1>Buscando seus produtos…</h1>
        <p>Consultando a fonte de dados disponível.</p>
      </main>
    );
  }
  return <Dashboard catalog={catalog} pending={pending} onRefresh={atualizar} />;
}
