#!/bin/sh
set -eu

resolver="${NGINX_DNS_RESOLVER:-$(awk '$1 == "nameserver" { print $2; exit }' /etc/resolv.conf)}"
if [ -z "$resolver" ]; then
  echo "No DNS resolver configured for Nginx." >&2
  exit 1
fi

NGINX_DNS_RESOLVER="$resolver" envsubst '${NGINX_DNS_RESOLVER}' \
  < /etc/nginx/nginx.conf.template \
  > /etc/nginx/conf.d/default.conf
