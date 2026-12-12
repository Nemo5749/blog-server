#!/usr/bin/env bash
# Verify DNS A record, TCP 80/443 reachability, HTTP->HTTPS redirect, TLS cert,
# and live blog/RSS responses for a public domain.
#
# Usage: ./scripts/verify-domain.sh <domain> [expected-ipv4]
set -euo pipefail

usage() {
    echo "Usage: $0 <domain> [expected-ipv4]" >&2
    exit 2
}

(( $# >= 1 && $# <= 2 )) || usage

domain=$1
expected_ip=${2:-}
failures=0

pass() { printf '[PASS] %s\n' "$1"; }
warn() { printf '[WARN] %s\n' "$1"; }
fail() { printf '[FAIL] %s\n' "$1" >&2; failures=$((failures + 1)); }

if [[ ! "$domain" =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z0-9]([a-z0-9-]*[a-z0-9])?$ ]]; then
    echo "Domain must be a bare lowercase hostname without scheme or path: $domain" >&2
    exit 2
fi

if [[ -n "$expected_ip" && ! "$expected_ip" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
    echo "Expected IPv4 address looks invalid: $expected_ip" >&2
    exit 2
fi

is_fake_ip() {
    # RFC 2544 benchmarking range (198.18.0.0/15) is commonly used by local TUN/proxy DNS.
    [[ "$1" =~ ^198\.(18|19|20)\. ]]
}

resolve_local_a() {
    if command -v dig >/dev/null 2>&1; then
        dig +short "$domain" A | grep -E '^([0-9]{1,3}\.){3}[0-9]{1,3}$' || true
    elif command -v getent >/dev/null 2>&1; then
        getent ahostsv4 "$domain" | awk '{print $1}' | sort -u || true
    elif command -v nslookup >/dev/null 2>&1; then
        nslookup "$domain" 2>/dev/null | awk '/^Address: / && $2 ~ /^[0-9.]+$/ {print $2}' || true
    fi
}

resolve_doh_a() {
    curl -fsS --max-time 8 -H 'accept: application/dns-json' \
        "https://dns.google/resolve?name=${domain}&type=A" 2>/dev/null \
        | python3 -c 'import json, sys
data = json.load(sys.stdin)
for ans in data.get("Answer", []):
    if ans.get("type") == 1 and ans.get("data"):
        print(ans["data"])' 2>/dev/null || true
}

echo "Verifying public domain: $domain"

# 1. DNS A record check
local_ips=$(resolve_local_a)
public_ips=$local_ips
first_local=$(printf '%s\n' "$local_ips" | head -n 1)

if [[ -z "$first_local" ]] || is_fake_ip "$first_local"; then
    if [[ -n "$first_local" ]]; then
        warn "Local DNS returned proxy/fake IP ($first_local); querying public DNS over HTTPS..."
    fi
    doh_ips=$(resolve_doh_a)
    if [[ -n "$doh_ips" ]]; then
        public_ips=$doh_ips
    fi
fi

resolved_ip=$(printf '%s\n' "$public_ips" | head -n 1)
if [[ -z "$resolved_ip" ]]; then
    fail "DNS A record lookup returned no IPv4 address for $domain"
elif [[ -n "$expected_ip" ]]; then
    if printf '%s\n' "$public_ips" | grep -Fxq "$expected_ip"; then
        resolved_ip=$expected_ip
        pass "DNS A record resolves $domain -> $expected_ip"
    else
        fail "DNS A record resolves $domain -> $(printf '%s' "$public_ips" | tr '\n' ' '), expected $expected_ip"
    fi
else
    pass "DNS A record resolves $domain -> $(printf '%s' "$public_ips" | tr '\n' ' ' | sed 's/ $//')"
fi

connect_ip=${expected_ip:-$resolved_ip}
resolve_80=()
resolve_443=()
if [[ -n "$connect_ip" ]]; then
    resolve_80=(--resolve "$domain:80:$connect_ip")
    resolve_443=(--resolve "$domain:443:$connect_ip")
fi

# 2. TCP port 80 & 443 reachability check
check_tcp_port() {
    local host=$1 port=$2
    python3 -c 'import socket, sys
s = socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=5)
s.close()' "$host" "$port" 2>/dev/null
}

tcp_target=${connect_ip:-$domain}
for port in 80 443; do
    if check_tcp_port "$tcp_target" "$port"; then
        pass "TCP port $port reachable on $tcp_target"
    else
        fail "TCP port $port unreachable on $tcp_target (check GCP firewall tags http-server/https-server)"
    fi
done

# 3. HTTP -> HTTPS automatic redirect
http_headers=$(curl -sSI --connect-timeout 5 --max-time 10 ${resolve_80[@]+"${resolve_80[@]}"} "http://$domain/" 2>/dev/null || true)
http_status=$(printf '%s\n' "$http_headers" | awk 'NR==1 {print $2}')
http_location=$(printf '%s\n' "$http_headers" | awk 'tolower($1)=="location:" {sub(/\r$/, "", $2); print $2; exit}')

if [[ "$http_status" =~ ^(301|308)$ && "$http_location" == "https://$domain/"* ]]; then
    pass "HTTP -> HTTPS redirect active (HTTP $http_status -> $http_location)"
else
    fail "Expected HTTP 301/308 redirect to https://$domain/, got status='${http_status:-none}' location='${http_location:-none}'"
fi

# 4. TLS certificate inspection & verification
cert_info=$(echo | openssl s_client -servername "$domain" -connect "${tcp_target}:443" 2>/dev/null \
    | openssl x509 -noout -subject -issuer -dates 2>/dev/null || true)
if [[ -n "$cert_info" ]]; then
    cert_issuer=$(printf '%s\n' "$cert_info" | sed -n 's/^issuer=//p' | sed 's/^ *//')
    cert_after=$(printf '%s\n' "$cert_info" | sed -n 's/^notAfter=//p' | sed 's/^ *//')
    pass "TLS certificate presented (issuer: ${cert_issuer:-unknown}, expires: ${cert_after:-unknown})"
else
    fail "Could not read TLS certificate from ${tcp_target}:443"
fi

# 5. HTTPS homepage and RSS content checks (strict TLS verification via curl)
home_code=$(curl -sS -o /dev/null --connect-timeout 5 --max-time 10 \
    ${resolve_443[@]+"${resolve_443[@]}"} -w '%{http_code}' "https://$domain/" 2>/dev/null || echo '000')
if [[ "$home_code" == "200" ]]; then
    pass "HTTPS homepage verified (https://$domain/ -> HTTP 200)"
else
    fail "HTTPS homepage check failed (https://$domain/ -> HTTP $home_code)"
fi

rss_body=$(curl -fsS --connect-timeout 5 --max-time 10 \
    ${resolve_443[@]+"${resolve_443[@]}"} "https://$domain/rss.xml" 2>/dev/null || true)
if [[ -n "$rss_body" && "$rss_body" == *"<rss"* && "$rss_body" == *"https://$domain/"* ]]; then
    pass "HTTPS RSS feed verified (https://$domain/rss.xml references https://$domain/)"
else
    fail "HTTPS RSS feed check failed or link does not match https://$domain/"
fi

if (( failures > 0 )); then
    printf '\nVerification finished with %d failure(s).\n' "$failures" >&2
    exit 1
fi

printf '\nAll checks passed for https://%s/\n' "$domain"
