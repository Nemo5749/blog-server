#!/usr/bin/env bash
# Verify DNS A record, TCP 80/443 reachability, HTTP->HTTPS redirect, TLS cert,
# and live blog/RSS responses for a public domain.
#
# Usage: ./scripts/verify-domain.sh <domain> [expected-ipv4]
# Strict monitoring: BLOG_MONITOR=1 requires expected-ipv4; both DoH resolvers must agree on A={expected}.
set -euo pipefail

usage() {
    echo "Usage: $0 <domain> [expected-ipv4]" >&2
    echo "  BLOG_MONITOR=1  strict mode for monitors (expected-ipv4 required)" >&2
    exit 2
}

(( $# >= 1 && $# <= 2 )) || usage

domain=$1
expected_ip=${2:-}
failures=0
monitor_mode=0
public_ips=
connect_ip=
if [[ "${BLOG_MONITOR:-}" == "1" ]]; then
    monitor_mode=1
fi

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

is_rfc2544_ip() {
    [[ "$1" =~ ^198\.(18|19)\. ]]
}

is_global_unicast_ipv4() {
    python3 -c 'import ipaddress, sys
try:
    addr = ipaddress.IPv4Address(sys.argv[1])
except ipaddress.AddressValueError:
    sys.exit(1)
if addr.is_global and not addr.is_multicast:
    sys.exit(0)
sys.exit(1)
' "$1" 2>/dev/null
}

if (( monitor_mode )); then
    if [[ -z "$expected_ip" ]]; then
        echo "BLOG_MONITOR=1 requires expected-ipv4 argument" >&2
        exit 2
    fi
    if ! is_global_unicast_ipv4 "$expected_ip"; then
        echo "BLOG_MONITOR=1 expected-ipv4 must be a global unicast address: $expected_ip" >&2
        exit 2
    fi
fi

ips_equal_sets() {
    local a="$1"
    local b="$2"
    [[ "$(printf '%s\n' "$a" | sed '/^$/d' | sort -u)" == "$(printf '%s\n' "$b" | sed '/^$/d' | sort -u)" ]]
}

exact_public_a_set() {
    local ips="$1"
    local expected="$2"
    local sorted count
    sorted=$(printf '%s\n' "$ips" | sed '/^$/d' | sort -u)
    count=$(printf '%s\n' "$sorted" | sed '/^$/d' | wc -l | tr -d ' ')
    [[ "$count" == "1" && "$sorted" == "$expected" ]]
}

validate_public_ip_set() {
    local ips="$1"
    local ip
    while IFS= read -r ip || [[ -n "$ip" ]]; do
        [[ -z "$ip" ]] && continue
        if ! is_global_unicast_ipv4 "$ip"; then
            fail "Rejected non-global or invalid A record: $ip"
            return 1
        fi
    done <<< "$(printf '%s\n' "$ips" | sed '/^$/d')"
    return 0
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

# Prints STATUS=<code|fail>, optional REJECTED=1, then global unicast A lines.
doh_query_a() {
    local resolver=$1
    local url
    case "$resolver" in
        google) url="https://dns.google/resolve?name=${domain}&type=A" ;;
        cloudflare) url="https://cloudflare-dns.com/dns-query?name=${domain}&type=A" ;;
        *) echo 'STATUS=fail'; return 0 ;;
    esac
    local payload
    payload=$(curl -fsS --max-time 8 -H 'accept: application/dns-json' "$url" 2>/dev/null) || {
        echo 'STATUS=fail'
        return 0
    }
    printf '%s' "$payload" | python3 -c 'import ipaddress, json, sys
raw = sys.stdin.read()
try:
    data = json.loads(raw)
except json.JSONDecodeError:
    print("STATUS=fail")
    raise SystemExit
status = data.get("Status")
if status is None:
    print("STATUS=fail")
    raise SystemExit
code = int(status)
print(f"STATUS={code}")
if code != 0:
    raise SystemExit
seen = []
rejected = False
for ans in data.get("Answer") or []:
    if ans.get("type") != 1 or not ans.get("data"):
        continue
    raw_ip = ans["data"].strip()
    try:
        addr = ipaddress.IPv4Address(raw_ip)
    except ipaddress.AddressValueError:
        rejected = True
        continue
    if not addr.is_global or addr.is_multicast:
        rejected = True
        continue
    seen.append(str(addr))
if rejected:
    print("REJECTED=1")
for ip in sorted(set(seen)):
    print(ip)
'
}

load_doh_result() {
    local resolver=$1
    local _out_status=$2
    local _out_ips=$3
    local line status ips rejected
    status=fail
    ips=
    rejected=0
    while IFS= read -r line || [[ -n "$line" ]]; do
        case "$line" in
            STATUS=*) status=${line#STATUS=} ;;
            REJECTED=1) rejected=1 ;;
            '')
                ;;
            *)
                ips=$(printf '%s\n%s' "$ips" "$line" | sed '/^$/d')
                ;;
        esac
    done < <(doh_query_a "$resolver")
    if (( rejected )); then
        fail "DoH ($resolver) returned invalid or non-global A records for $domain"
    fi
    printf -v "$_out_status" '%s' "$status"
    printf -v "$_out_ips" '%s' "$ips"
}

cert_days_remaining() {
    local host=$1
    local err_file=$2
    python3 -c 'import ssl, socket, sys, datetime
host, sni = sys.argv[1], sys.argv[2]
err_path = sys.argv[3]
ctx = ssl.create_default_context()
with socket.create_connection((host, 443), timeout=5) as sock:
    with ctx.wrap_socket(sock, server_hostname=sni) as ssock:
        cert = ssock.getpeercert()
after = cert.get("notAfter")
if not after:
    print("-1")
    raise SystemExit(1)
exp = datetime.datetime.strptime(after, "%b %d %H:%M:%S %Y %Z")
now = datetime.datetime.utcnow()
delta = exp - now
print(int(delta.total_seconds() // 86400))
issuer = dict(x[0] for x in cert.get("issuer", ()))
org = issuer.get("organizationName", "")
cn = issuer.get("commonName", "")
label = org or cn or "unknown"
with open(err_path, "w", encoding="utf-8") as err:
    err.write("issuer=" + label + "\n")
    err.write("notAfter=" + after + "\n")
' "$host" "$domain" "$err_file"
}

abort_after_dns() {
    if (( failures > 0 )) || [[ -z "$public_ips" ]] || [[ -z "$connect_ip" ]]; then
        printf '\nVerification stopped after DNS failure (%d error(s)); no TCP/HTTP checks run.\n' "$failures" >&2
        exit 1
    fi
}

echo "Verifying public domain: $domain"

# --- 1. DNS A record (local + DoH cross-check) ---
local_ips=$(resolve_local_a | sort -u)
local_list=$(printf '%s\n' "$local_ips" | sed '/^$/d')

google_status=fail
google_ips=
cf_status=fail
cf_ips=
load_doh_result google google_status google_ips
load_doh_result cloudflare cf_status cf_ips

google_ok=0
cf_ok=0
[[ "$google_status" == "0" ]] && google_ok=1
[[ "$cf_status" == "0" ]] && cf_ok=1

if (( monitor_mode )); then
    monitor_dns_ok=1
    if (( ! google_ok )); then
        fail "BLOG_MONITOR=1: Google DoH A query failed (status=${google_status})"
        monitor_dns_ok=0
    fi
    if (( ! cf_ok )); then
        fail "BLOG_MONITOR=1: Cloudflare DoH A query failed (status=${cf_status})"
        monitor_dns_ok=0
    fi
    if (( monitor_dns_ok )) && [[ -z "$google_ips" || -z "$cf_ips" ]]; then
        fail "BLOG_MONITOR=1: DoH returned no A records for $domain"
        monitor_dns_ok=0
    fi
    if (( monitor_dns_ok )) && ! validate_public_ip_set "$google_ips"; then
        monitor_dns_ok=0
    fi
    if (( monitor_dns_ok )) && ! ips_equal_sets "$google_ips" "$cf_ips"; then
        fail "BLOG_MONITOR=1: DoH A sets differ (google: $(echo "$google_ips" | tr '\n' ' '); cloudflare: $(echo "$cf_ips" | tr '\n' ' '))"
        monitor_dns_ok=0
    fi
    if (( monitor_dns_ok )) && ! exact_public_a_set "$google_ips" "$expected_ip"; then
        fail "BLOG_MONITOR=1: public A must be exactly ${expected_ip} (got: $(echo "$google_ips" | tr '\n' ' '))"
        monitor_dns_ok=0
    fi
    if (( monitor_dns_ok )); then
        public_ips=$google_ips
        connect_ip=$expected_ip
        pass "DNS A record (strict DoH) $domain -> $expected_ip"
    fi
else
    if (( google_ok && cf_ok )); then
        if [[ -z "$google_ips" && -z "$cf_ips" ]]; then
            fail "DoH returned NOERROR but no A records for $domain"
        elif ! ips_equal_sets "$google_ips" "$cf_ips"; then
            fail "Google and Cloudflare DoH A records disagree (google: $(echo "$google_ips" | tr '\n' ' '); cloudflare: $(echo "$cf_ips" | tr '\n' ' '))"
        else
            public_ips=$google_ips
            validate_public_ip_set "$public_ips" || public_ips=
            pass "DNS A record (DoH consensus) $domain -> $(echo "$public_ips" | tr '\n' ' ' | sed 's/ $//')"
        fi
    elif (( google_ok )); then
        warn "Cloudflare DoH unavailable (status=${cf_status}); using Google DoH only"
        if [[ -z "$google_ips" ]]; then
            fail "Google DoH returned no A records for $domain"
        else
            public_ips=$google_ips
            validate_public_ip_set "$public_ips" || public_ips=
            pass "DNS A record (Google DoH) $domain -> $(echo "$public_ips" | tr '\n' ' ' | sed 's/ $//')"
        fi
    elif (( cf_ok )); then
        warn "Google DoH unavailable (status=${google_status}); using Cloudflare DoH only"
        if [[ -z "$cf_ips" ]]; then
            fail "Cloudflare DoH returned no A records for $domain"
        else
            public_ips=$cf_ips
            validate_public_ip_set "$public_ips" || public_ips=
            pass "DNS A record (Cloudflare DoH) $domain -> $(echo "$public_ips" | tr '\n' ' ' | sed 's/ $//')"
        fi
    else
        warn "Both DoH resolvers failed (google=${google_status}, cloudflare=${cf_status})"
        fail "Public DNS verification failed: at least one DoH resolver must succeed"
    fi

    if [[ -n "$local_list" && -n "$public_ips" ]]; then
        first_local=$(printf '%s\n' "$local_list" | head -n 1)
        if is_rfc2544_ip "$first_local"; then
            warn "Local DNS returned RFC 2544 range ($first_local); using DoH result for connections"
        elif ! ips_equal_sets "$local_list" "$public_ips"; then
            warn "Local DNS A set differs from public DoH ($(echo "$local_list" | tr '\n' ' ') vs $(echo "$public_ips" | tr '\n' ' '))"
        fi
    fi

    if [[ -z "$public_ips" ]]; then
        fail "DNS A record lookup returned no verified IPv4 address for $domain"
    elif [[ -n "$expected_ip" ]]; then
        if printf '%s\n' "$public_ips" | grep -Fxq "$expected_ip"; then
            connect_ip=$expected_ip
            pass "DNS expected IPv4 $expected_ip present in public A set"
        else
            fail "DNS A record $(echo "$public_ips" | tr '\n' ' ') does not include expected $expected_ip"
        fi
    else
        connect_ip=$(printf '%s\n' "$public_ips" | head -n 1)
    fi
fi

if [[ -n "$connect_ip" ]] && [[ -n "$public_ips" ]]; then
    if ! printf '%s\n' "$public_ips" | grep -Fxq "$connect_ip"; then
        fail "Refusing to connect: target IP $connect_ip not in verified public A set"
        connect_ip=
    fi
fi

abort_after_dns

resolve_80=(--resolve "$domain:80:$connect_ip")
resolve_443=(--resolve "$domain:443:$connect_ip")
tcp_target=$connect_ip

# --- 2. TCP port 80 & 443 ---
check_tcp_port() {
    local host=$1 port=$2
    python3 -c 'import socket, sys
s = socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=5)
s.close()' "$host" "$port" 2>/dev/null
}

for port in 80 443; do
    if check_tcp_port "$tcp_target" "$port"; then
        pass "TCP port $port reachable on $tcp_target"
    else
        fail "TCP port $port unreachable on $tcp_target (check GCP firewall tags http-server/https-server)"
    fi
done

# --- 3. HTTP -> HTTPS redirect ---
http_headers=$(curl -sSI --connect-timeout 5 --max-time 10 "${resolve_80[@]}" "http://$domain/" 2>/dev/null || true)
http_status=$(printf '%s\n' "$http_headers" | awk 'NR==1 {print $2}')
http_location=$(printf '%s\n' "$http_headers" | awk 'tolower($1)=="location:" {sub(/\r$/, "", $2); print $2; exit}')

if [[ "$http_status" =~ ^(301|308)$ && "$http_location" == "https://$domain/"* ]]; then
    pass "HTTP -> HTTPS redirect active (HTTP $http_status -> $http_location)"
else
    fail "Expected HTTP 301/308 redirect to https://$domain/, got status='${http_status:-none}' location='${http_location:-none}'"
fi

# --- 4. TLS certificate ---
cert_err=$(mktemp "${TMPDIR:-/tmp}/verify-domain-cert.XXXXXX")
cert_days=
if cert_days=$(cert_days_remaining "$tcp_target" "$cert_err"); then
    cert_issuer=$(sed -n 's/^issuer=//p' "$cert_err" | head -n 1)
    cert_after=$(sed -n 's/^notAfter=//p' "$cert_err" | head -n 1)
    pass "TLS certificate presented (issuer: ${cert_issuer:-unknown}, expires: ${cert_after:-unknown}, ${cert_days} day(s) remaining)"
    if (( monitor_mode )) && [[ "$cert_days" -lt 14 ]]; then
        fail "BLOG_MONITOR=1: certificate expires in ${cert_days} day(s) (< 14 days)"
    fi
else
    fail "Could not read TLS certificate from ${tcp_target}:443"
fi
rm -f "$cert_err"

# --- 5. HTTPS homepage and RSS ---
home_code=$(curl -sS -o /dev/null --connect-timeout 5 --max-time 10 \
    "${resolve_443[@]}" -w '%{http_code}' "https://$domain/" 2>/dev/null || echo '000')
if [[ "$home_code" == "200" ]]; then
    pass "HTTPS homepage verified (https://$domain/ -> HTTP 200)"
else
    fail "HTTPS homepage check failed (https://$domain/ -> HTTP $home_code)"
fi

rss_body=$(curl -fsS --connect-timeout 5 --max-time 10 \
    "${resolve_443[@]}" "https://$domain/rss.xml" 2>/dev/null || true)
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
