#!/usr/bin/env python3
"""The Caddyfile for the API plane: python3 caddyfile.py <api_url> <agent_url> <gateway_port> <agent_port>

Host names get real certificates (Caddy asks Let's Encrypt itself; DNS must point at the server and 80/443 be open).
A bare IP address cannot get one, so each address is served with Caddy's own certificate (`tls internal`): the traffic is encrypted, but browsers and curl warn
until a domain is set (curl needs -k). The API is on 443 and, when both URLs share one IP, the agent on the port its URL names (8443 by default).
"""
import re
import sys
from urllib.parse import urlsplit

api_url, agent_url, gateway, agent = sys.argv[1:5]


def site(url: str, default_port: int | None) -> tuple[str, bool]:
    parts = urlsplit(url)
    host, port = parts.hostname or "", parts.port or default_port
    is_ip = bool(re.fullmatch(r"[0-9.]+", host)) or ":" in host
    label = host if port in (None, 443) else f"{host}:{port}"
    return (f"https://{label}" if is_ip else label), is_ip


api_site, api_ip = site(api_url, None)
agent_site, agent_ip = site(agent_url, 8443 if urlsplit(agent_url).hostname == urlsplit(api_url).hostname else None)
if api_site == agent_site:
    sys.exit("the API and the agent need different addresses (or different ports when they share an IP)")


def block(label: str, ip: bool, upstream: str, stream: bool) -> str:
    lines = [f"{label} {{"]
    if ip:
        lines.append("\ttls internal")
    lines.append("\tencode zstd gzip")
    lines.append(f"\treverse_proxy {upstream}" + (" {\n\t\tflush_interval -1\n\t}" if stream else ""))
    lines.append("}")
    return "\n".join(lines)


print(block(api_site, api_ip, f"127.0.0.1:{gateway}", True))
print()
print(block(agent_site, agent_ip, f"127.0.0.1:{agent}", False))
