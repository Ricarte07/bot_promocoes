#!/bin/sh
# As URLs do banco no .env apontam o certificado num caminho do Windows
# (sslrootcert=C:/Users/.../supabase-ca.crt), que não existe dentro do container.
# Aqui o caminho é trocado pelo certificado montado em /certs, sem mostrar a URL.
set -eu
CERT=/certs/supabase-ca.crt
if [ -f "$CERT" ]; then
  for nome in DATABASE_URL NOTIFIER_DATABASE_URL BACKUP_DATABASE_URL; do
    valor=$(printenv "$nome" || true)
    case "$valor" in
      *sslrootcert=*)
        novo=$(printf '%s' "$valor" | sed -E "s#sslrootcert=[^&]*#sslrootcert=$CERT#")
        export "$nome=$novo"
        ;;
    esac
  done
fi
exec "$@"
