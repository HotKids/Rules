"""Offline tests for Surge matchers and the per-run RIPEstat snapshot."""
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from support import load_rules
from rule_sync import singbox_asn as routes
from module_sync.convert import stash_diagnostic_level

sync = load_rules()


class SingBoxRulesTests(unittest.TestCase):
    def test_surge_globs_cross_dots_but_respect_literal_suffix_and_anchors(self):
        text = ("payload:\n  - DOMAIN-WILDCARD,*play*.google.com\n"
                "  - DOMAIN-WILDCARD,scontent-*.xx.fbcdn.net\n"
                "  - DOMAIN-WILDCARD,cdn[0-9]?.example.org\n")
        patterns = json.loads(sync.convert_classical_payload_to_singbox(text))["rules"][0]["domain_regex"]
        for domain in ("PLAY.google.com", "a.player.x.google.com", "scontent-.xx.fbcdn.net", "cdn1a.example.org"):
            self.assertTrue(any(re.search(p, domain) for p in patterns), domain)
        for domain in ("play.google.com.bad", "playZgoogle.com", "ascontent-a.xx.fbcdn.net", "cdnab.example.org"):
            self.assertFalse(any(re.search(p, domain) for p in patterns), domain)

    def test_asn_matches_are_deduplicated_and_logical_rules_cannot_be_broadened(self):
        text = ("payload:\n  - IP-ASN,123,no-resolve\n  - IP-CIDR,8.8.8.0/24\n"
                "  - AND,((IP-ASN,123,no-resolve),(DOMAIN-WILDCARD,*.example.org))\n"
                "  - AND,((IP-ASN,456),(DOMAIN,never.example.org))\n")
        values = {"123": ["8.8.8.0/24", "2607:6bc0::/48"], "456": []}
        items = json.loads(sync.convert_classical_payload_to_singbox(text, asn=values.__getitem__))["rules"]
        self.assertEqual(len(items), 2)
        self.assertEqual(set(items[0]["ip_cidr"]), set(values["123"]))
        self.assertEqual(items[1]["rules"], [{"ip_cidr": values["123"]},
                                             {"domain_regex": [r"(?i)^.*\.example\.org$"]}])

    def test_clash_omits_surge_only_matching_options(self):
        payload = sync.convert_clash([
            'DOMAIN,a.example,extended-matching',
            'DOMAIN-SUFFIX,b.example,pre-matching,extended-matching',
            'IP-CIDR,192.0.2.0/24,no-resolve,pre-matching',
            'AND,((DOMAIN,c.example,extended-matching),(DST-PORT,443))',
            'DOMAIN-KEYWORD,extended-matching',
        ])
        self.assertEqual(payload, 'payload:\n  - DOMAIN,a.example\n  - DOMAIN-SUFFIX,b.example\n'
                         '  - IP-CIDR,192.0.2.0/24,no-resolve\n'
                         '  - AND,((DOMAIN,c.example),(DST-PORT,443))\n'
                         '  - DOMAIN-KEYWORD,extended-matching\n')

    def test_nested_cidr_options_and_negated_regex(self):
        raw = r'AND,((IP-CIDR,192.0.2.0/24),(OR,((IP-CIDR6,2001:db8::/32),(NOT,((DOMAIN-REGEX,"^x{1,3}\.test$"))))))'
        payload = sync.convert_clash([sync.ensure_cidr_no_resolve(raw)])
        data = json.loads(sync.convert_classical_payload_to_singbox(payload))['rules'][0]
        self.assertEqual(data['rules'][0], {'ip_cidr': ['192.0.2.0/24']})
        inner = data['rules'][1]
        self.assertEqual(inner['mode'], 'or')
        self.assertEqual(inner['rules'], [{'ip_cidr': ['2001:db8::/32']},
                                          {'domain_regex': [r'^x{1,3}\.test$'], 'invert': True}])

    def test_malformed_or_unsupported_conditions_never_leave_a_partial_match(self):
        for child in ('IP-ASN', 'DOMAIN,', 'NOT,((DOMAIN,a),(DOMAIN,b))', 'DOMAIN,a,unexpected'):
            with self.assertRaises(ValueError):
                sync.convert_classical_payload_to_singbox(f'payload:\n  - AND,((DOMAIN,a),({child}))')
        self.assertIsNone(sync.convert_classical_payload_to_singbox(
            'payload:\n  - OR,((DOMAIN,a),(NOT,((USER-AGENT,foo))))'))

    def test_stash_only_downgrades_known_compatibility_messages(self):
        for flag in ("nested condition flags", "extended-matching"):
            self.assertEqual(stash_diagnostic_level("[Rule] Surge-only options omitted: " + flag), "INFO")
        for warning in ("[Rule] Surge-only options omitted: new-option", "[Rule] UNKNOWN,example,DIRECT",
                        "[Rule] pre-matching omitted for incompatible rule: PROTOCOL,QUIC,REJECT"):
            self.assertEqual(stash_diagnostic_level(warning), "WARN")


class ASNTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "snapshot.json"
        end = "2026-12-12T00:00:00"
        start = "2026-12-11T00:00:00"
        self.announced = {"resource": "5111", "query_endtime": end, "latest_time": end,
                          "prefixes": [{"prefix": prefix, "timelines": [{"starttime": start, "endtime": stop}]}
                                       for prefix, stop in (("80.47.64.0/19", end), ("80.47.95.0/24", end),
                                                            ("80.47.96.0/24", start))]}
        self.status = {"resource": "80.47.64.0/19", "query_time": end, "origins": [{"origin": 5111}],
                       "more_specifics": [{"prefix": "80.47.64.0/20", "origin": 2497},
                                          {"prefix": "80.47.80.0/20", "origin": 2497},
                                          {"prefix": "80.47.95.0/24", "origin": 5111}]}

    def test_only_the_most_specific_owner_matches_and_requests_are_shared(self):
        snapshot = routes.ASNPrefixes(self.path)
        with patch.object(routes, "_query", side_effect=[self.announced, self.status]) as fetch:
            for name in ("Child", "Aggregate"):
                text = sync.convert_classical_payload_to_singbox("payload:\n  - IP-ASN,5111\n", name, asn=snapshot)
                self.assertEqual(json.loads(text)["rules"], [{"ip_cidr": ["80.47.95.0/24"]}])
        self.assertEqual(fetch.call_count, 2)
        snapshot.save()
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved["5111"], ["80.47.95.0/24"])
        self.assertEqual(saved["_status"]["5111"]["failures"], 0)
        self.assertTrue(saved["_status"]["5111"]["verified"])

    def test_budget_is_shared_and_fallback_age_survives_repeated_failures(self):
        self.path.write_text(json.dumps({"5111": ["80.47.95.0/24"], "123": [],
            "_status": {"5111": {"verified": "2026-01-01", "failures": 2}}}))
        snapshot = routes.ASNPrefixes(self.path, budget=0)
        with patch.object(routes, "fetch_url") as network, patch("builtins.print") as log:
            self.assertEqual(snapshot("5111"), ["80.47.95.0/24"])
            self.assertIn("::warning::", log.call_args.args[0])
            self.assertEqual(snapshot("123"), [])
            network.assert_not_called()
        snapshot.save()
        state = json.loads(self.path.read_text())["_status"]
        self.assertEqual(state["5111"], {"verified": "2026-01-01", "failures": 3})
        with patch.object(routes, "_query", return_value=dict(self.announced, prefixes=[])):
            next_run = routes.ASNPrefixes(self.path)
            self.assertEqual(next_run("5111"), [])
            next_run.save()
            self.assertEqual(json.loads(self.path.read_text())["_status"]["5111"]["failures"], 0)

    def test_mixed_origins_and_withdrawals_are_not_used(self):
        self.status["more_specifics"].append({"prefix": "80.47.95.0/24", "origin": 2497})
        with patch.object(routes, "_query", side_effect=[self.announced, self.status]):
            self.assertEqual(routes.announced_prefixes(5111), [])

    def test_failed_incomplete_or_inconsistent_queries_reuse_previous_data(self):
        self.path.write_text('{"5111":["80.47.95.0/24"]}')
        for attempt, failure in enumerate((routes.DownloadError("fixture", "timeout"), {},
                        dict(self.status, query_time="old"),
                        dict(self.status, more_specifics=self.status["more_specifics"] * 17)), 1):
            snapshot = routes.ASNPrefixes(self.path)
            with patch.object(routes, "_query", side_effect=[self.announced, failure]), patch("builtins.print") as log:
                self.assertEqual(snapshot("5111"), ["80.47.95.0/24"])
                warnings = [str(call) for call in log.call_args_list if "::warning:: AS5111" in str(call)]
                self.assertEqual(len(warnings), int(attempt >= 3))
            snapshot.save()
        with patch.object(routes, "_query", return_value={}):
            with self.assertRaisesRegex(ValueError, "no verified snapshot"):
                routes.ASNPrefixes(self.path)("123")

    def test_explicit_withdrawal_is_different_from_a_failed_request(self):
        self.path.write_text('{"5111":["80.47.95.0/24"]}')
        with patch.object(routes, "_query", return_value=dict(self.announced, prefixes=[])):
            self.assertEqual(routes.ASNPrefixes(self.path)("5111"), [])
