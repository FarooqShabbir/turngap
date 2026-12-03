#!/usr/bin/env bash
# Run the whole site locally with working accounts:
#   dev/serve.sh            fresh database, admin = admin@turngap.test, http://127.0.0.1:54321
# Emails (confirm / reset links) print in this terminal and at http://127.0.0.1:54321/dev/mail
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; root="$(dirname "$here")"
PORT="${PORT:-54321}"; ADMIN_EMAIL="${ADMIN_EMAIL:-admin@turngap.test}"
"$here/db.sh" reset
psql -h 127.0.0.1 -p "${TG_PGPORT:-54329}" -U postgres -d turngap -qX -c "insert into private.admin_emails (email) values ('$ADMIN_EMAIL') on conflict do nothing"
export JWT_SECRET="${JWT_SECRET:-local-dev-secret-not-for-production-0123456789}"
ANON=$(python3 -c "import jwt,os; print(jwt.encode({'role':'anon','iss':'fakebase','iat':1700000000}, os.environ['JWT_SECRET'], algorithm='HS256'))")
SUPABASE_URL="http://127.0.0.1:$PORT" SUPABASE_ANON_KEY="$ANON" python3 "$root/web/build.py" --out "$root/web/dist-dev"
echo "admin email: $ADMIN_EMAIL (sign up with it, confirm from /dev/mail, then sign in)"
STATIC="$root/web/dist-dev" PORT="$PORT" exec python3 "$here/fakebase.py"
