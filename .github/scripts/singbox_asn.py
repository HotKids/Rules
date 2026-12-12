"""Resolve IP-ASN to a per-run snapshot of RIPE RIS routes for sing-box."""
from datetime import datetime
from ipaddress import collapse_addresses, ip_network
import json

from _common import DownloadError, fetch_url, write_if_changed


def _query(endpoint, resource):
    url = f"https://stat.ripe.net/data/{endpoint}/data.json?resource={resource}"
    response = json.loads(fetch_url(url, "sync-rules/1.0", timeout=10, total_timeout=24))
    if response["status"] != "ok" or response["data_call_name"] != endpoint:
        raise ValueError("RIPEstat request failed")
    return response["data"]


def _network(value):
    net = ip_network(value)
    if not net.is_global or net.is_multicast or not net.prefixlen:
        raise ValueError("Unsafe announced prefix")
    return net


def _collapse(networks):
    return [net for version in (4, 6)
            for net in collapse_addresses(n for n in networks if n.version == version)]


def _subtract(networks, excluded):
    for net in networks:
        if net.subnet_of(excluded):
            continue
        if excluded.subnet_of(net):
            yield from net.address_exclude(excluded)
        else:
            yield net


def _owned_routes(asn, root, snapshot):
    data = _query("routing-status", root)
    if ip_network(data["resource"]) != root or data["query_time"] != snapshot:
        raise ValueError("Inconsistent routing snapshot")
    # RIPEstat limits more_specifics to 50 routes. Never assume a capped list
    # is complete, especially for a rule set used for dropping connections.
    children = data["more_specifics"]
    if not isinstance(children, list) or len(children) >= 50 or not data["origins"]:
        raise ValueError("Incomplete routing status")
    origins = {root: {int(item["origin"]) for item in data["origins"]}}
    if asn not in origins[root]:
        raise ValueError("Origin changed during lookup")
    for item in children:
        child = ip_network(item["prefix"])
        if child == root or not child.subnet_of(root):
            raise ValueError("Invalid more-specific route")
        origins.setdefault(child, set()).add(int(item["origin"]))

    # Longest prefix wins. Subtract foreign and shared subnets before adding
    # back any more-specific routes announced exclusively by this ASN.
    for net, owners in origins.items():
        if owners != {asn}:
            continue
        parts = [net]
        for other, other_owners in origins.items():
            if other_owners == {asn} or not other.subnet_of(net):
                continue
            parts = list(_subtract(parts, other))
        yield from parts


def announced_prefixes(asn):
    data = _query("announced-prefixes", f"AS{asn}")
    snapshot = data["query_endtime"]
    end = datetime.fromisoformat(snapshot)
    if (str(data["resource"]) != str(asn) or snapshot != data["latest_time"]
            or not isinstance(data["prefixes"], list)):
        raise ValueError("Invalid ASN snapshot")
    active = set()
    for row in data["prefixes"]:
        if not row["timelines"]:
            raise ValueError("Missing announcement history")
        for interval in row["timelines"]:
            start, stop = (datetime.fromisoformat(interval[k]) for k in ("starttime", "endtime"))
            if not start <= stop <= end:
                raise ValueError("Invalid announcement history")
            if stop == end:
                active.add(_network(row["prefix"]))
    # Query only actual covering announcements. Combining adjacent prefixes
    # before checking their origins could invent an unannounced parent.
    roots = []
    for net in sorted(active, key=lambda n: (n.version, n)):
        if not roots or net.version != roots[-1].version or not net.subnet_of(roots[-1]):
            roots.append(net)
    owned = [net for root in roots for net in _owned_routes(asn, root, snapshot)]
    return [str(net) for net in _collapse(owned)]


class ASNPrefixes:
    """Share one lookup across the Clash and Surge conversion stages."""

    def __init__(self, path):
        self.path = path
        self.previous = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        self.current = {}

    def cached(self, number):
        values = self.previous.get(number)
        if not isinstance(values, list):
            raise ValueError(f"IP-ASN {number}: no verified snapshot available")
        return [str(_network(value)) for value in values]

    def __call__(self, number):
        if not number.isascii() or not number.isdecimal() or not 0 < int(number) < 4294967295:
            raise ValueError("Invalid IP-ASN number")
        number = str(int(number))
        if number not in self.current:
            try:
                values = announced_prefixes(int(number))
            except (DownloadError, ValueError, KeyError, TypeError) as error:
                values = self.cached(number)
                print(f"  [WARN] AS{number} 查询失败，沿用上次已验证的 {len(values)} 个网段 ({error})")
            else:
                old = set(self.previous.get(number, []))
                print(f"  [INFO] AS{number}: {len(values)} 个网段，"
                      f"+{len(set(values) - old)} -{len(old - set(values))}")
            self.current[number] = values
        return self.current[number]

    def save(self):
        if self.current or self.previous:
            write_if_changed(self.path, json.dumps(self.current, indent=2, sort_keys=True) + "\n")
