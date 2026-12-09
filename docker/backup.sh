#!/bin/sh
# Cópia do banco oficial uma vez por dia, guardada na pasta BACKUP_DIR do notebook.
# Mantém os últimos BACKUP_DIAS dias. Ao subir, faz uma cópia na hora se a última
# tiver mais de 20 h (o notebook pode ter passado a noite desligado).
set -eu
DESTINO=/backups
DIAS=${BACKUP_DIAS:-14}

if [ -z "${BACKUP_DATABASE_URL:-}" ]; then
  echo "backup: falta BACKUP_DATABASE_URL no .env (usuário backup_leitura, sql/010)" >&2
  exit 1
fi

copiar() {
  nome="bufos-$(date -u +%Y%m%d-%H%M).dump"
  # Formato custom (-Fc): comprimido e restaurável com pg_restore.
  # --enable-row-security: as tabelas têm RLS e o backup_leitura lê por política.
  if pg_dump --format=custom --no-owner --no-privileges --enable-row-security \
       --schema=public --file="$DESTINO/$nome.parcial" "$BACKUP_DATABASE_URL" 2>/tmp/erro; then
    mv "$DESTINO/$nome.parcial" "$DESTINO/$nome"
    echo "backup: $nome ($(du -h "$DESTINO/$nome" | cut -f1))"
  else
    rm -f "$DESTINO/$nome.parcial"
    # Só a última linha do erro, sem a URL (o pg_dump não a imprime).
    echo "backup: falhou: $(tail -n 1 /tmp/erro)" >&2
  fi
  find "$DESTINO" -name 'bufos-*.dump' -mtime +"$DIAS" -delete
}

while true; do
  recente=$(find "$DESTINO" -name 'bufos-*.dump' -mmin -1200 | head -n 1)
  [ -z "$recente" ] && copiar
  sleep 3600
done
