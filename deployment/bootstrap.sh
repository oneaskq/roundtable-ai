#!/bin/sh
# Idempotent first-time preparation for Docker Compose production deployment.
# Generates local PostgreSQL TLS certificates (required for PGSSLMODE=verify-full)
# and initializes .env.production with fresh random cryptographic secrets if absent.
set -eu

ROOT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
CERT_DIR="$ROOT_DIR/deployment/certs"
ENV_FILE="$ROOT_DIR/.env.production"
EXAMPLE_FILE="$ROOT_DIR/deployment/production.env.example"

if ! command -v openssl >/dev/null 2>&1; then
  echo "错误：未找到 openssl 命令，请先安装 openssl（例如 sudo apt-get install -y openssl）。" >&2
  exit 1
fi

mkdir -p "$CERT_DIR"
chmod 700 "$CERT_DIR"

if [ ! -f "$CERT_DIR/ca.crt" ] || [ ! -f "$CERT_DIR/server.crt" ] || [ ! -f "$CERT_DIR/server.key" ]; then
  echo "正在为内建 PostgreSQL 生成 TLS 证书（用于 PGSSLMODE=verify-full）..."
  TMP_EXT="$(mktemp)"
  trap 'rm -f "$TMP_EXT" "$CERT_DIR/server.csr" "$CERT_DIR/ca.srl"' EXIT

  openssl req -x509 -newkey rsa:4096 -nodes -days 3650 \
    -keyout "$CERT_DIR/ca.key" \
    -out "$CERT_DIR/ca.crt" \
    -subj "/CN=Roundtable Local DB CA" >/dev/null 2>&1

  openssl req -newkey rsa:2048 -nodes \
    -keyout "$CERT_DIR/server.key" \
    -out "$CERT_DIR/server.csr" \
    -subj "/CN=db" >/dev/null 2>&1

  cat > "$TMP_EXT" <<'EOF'
basicConstraints=CA:FALSE
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:db,DNS:localhost
EOF

  openssl x509 -req -in "$CERT_DIR/server.csr" \
    -CA "$CERT_DIR/ca.crt" -CAkey "$CERT_DIR/ca.key" -CAcreateserial \
    -out "$CERT_DIR/server.crt" -days 3650 \
    -extfile "$TMP_EXT" >/dev/null 2>&1

  chmod 600 "$CERT_DIR/ca.key" "$CERT_DIR/server.key"
  chmod 644 "$CERT_DIR/ca.crt" "$CERT_DIR/server.crt"
  echo "数据库 TLS 证书已生成在 deployment/certs/。"
else
  echo "已检测到现有数据库 TLS 证书，跳过重新生成。"
fi

if [ ! -f "$ENV_FILE" ]; then
  echo "正在生成 .env.production 并自动填入随机加密密钥..."
  SECRET_KEY="$(openssl rand -base64 48 | tr '+/' '-_' | tr -d '=\n')"
  FERNET_KEY="$(openssl rand -base64 32 | tr '+/' '-_' | tr -d '\n')"
  DB_PASS="$(openssl rand -base64 24 | tr -dc 'A-Za-z0-9' | head -c 24)"
  INVITE_CODE="$(openssl rand -base64 18 | tr '+/' '-_' | tr -d '=\n')"

  umask 077
  sed \
    -e "s|^DJANGO_SECRET_KEY=.*|DJANGO_SECRET_KEY=$SECRET_KEY|" \
    -e "s|^MFA_ENCRYPTION_KEY=.*|MFA_ENCRYPTION_KEY=$FERNET_KEY|" \
    -e "s|^POSTGRES_DB=.*|POSTGRES_DB=roundtable|" \
    -e "s|^POSTGRES_USER=.*|POSTGRES_USER=roundtable|" \
    -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$DB_PASS|" \
    -e "s|^POSTGRES_HOST=.*|POSTGRES_HOST=db|" \
    -e "s|^PGSSLROOTCERT=.*|PGSSLROOTCERT=/certs/ca.crt|" \
    -e "s|^ROUNDTABLE_TRUST_PROXY_TLS=.*|ROUNDTABLE_TRUST_PROXY_TLS=1|" \
    -e "s|^ROUNDTABLE_TRUSTED_PROXY_NETS=.*|ROUNDTABLE_TRUSTED_PROXY_NETS=172.30.0.0/24|" \
    -e "s|^ROUNDTABLE_INVITE_CODE=.*|ROUNDTABLE_INVITE_CODE=$INVITE_CODE|" \
    "$EXAMPLE_FILE" > "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  echo ""
  echo "已完成初始化！接下来请编辑 .env.production，补全以下几项："
  echo "  1. ROUNDTABLE_DOMAIN、DJANGO_ALLOWED_HOSTS、PUBLIC_BASE_URL（填你的真实域名）"
  echo "  2. EMAIL_HOST、EMAIL_HOST_USER、EMAIL_HOST_PASSWORD、DEFAULT_FROM_EMAIL（填发信邮箱）"
  echo "  3. 按需修改 ROUNDTABLE_REGISTRATION_MODE（默认 closed，改成 invite 可凭邀请码自助注册）"
  echo ""
  echo "提醒：请务必把 .env.production 妥善备份到离线安全位置；丢失 MFA_ENCRYPTION_KEY 会导致已保存的加密密钥无法解密。"
else
  echo "已检测到现有 .env.production，未做覆盖。"
fi
