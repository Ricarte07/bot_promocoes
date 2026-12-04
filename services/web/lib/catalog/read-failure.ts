// Em que ponto a leitura do catálogo parou: é o que o log do servidor mostra quando falha.
export type ReadStage =
  | 'configurar'
  | 'conectar'
  | 'ler_ofertas'
  | 'ler_historico'
  | 'montar_lista'
  | 'ler_arquivo';

// Falha com a etapa e só o código do erro (28P01 = senha errada, ENOTFOUND, ETIMEDOUT...).
// A mensagem original fica de fora de propósito: ela pode trazer endereço ou usuário do banco.
export class ReadFailure extends Error {
  readonly stage: ReadStage;
  readonly code: string;

  constructor(stage: ReadStage, code: string) {
    super(`leitura parou em ${stage} (${code})`);
    this.name = 'ReadFailure';
    this.stage = stage;
    this.code = code;
  }
}

// Aceita só códigos curtos e simples; qualquer outra coisa vira SEM_CODIGO.
export function errorCode(error: unknown): string {
  const code = (error as { code?: unknown } | null)?.code;
  return typeof code === 'string' && /^[A-Z0-9_]{2,24}$/i.test(code) ? code : 'SEM_CODIGO';
}

// Roda uma etapa e, se ela falhar, troca o erro por um ReadFailure com o nome da etapa.
export async function inStage<T>(stage: ReadStage, run: () => T | Promise<T>): Promise<T> {
  try {
    return await run();
  } catch (error) {
    if (error instanceof ReadFailure) throw error;
    throw new ReadFailure(stage, errorCode(error));
  }
}
