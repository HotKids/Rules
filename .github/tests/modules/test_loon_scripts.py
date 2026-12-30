"""Native Loon script outputs are adapted without a QX text-body facade."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import support  # Add the scripts directory to the import path.
from module_sync import loon_scripts as loon
from module_sync.convert import merge_modules, parse_module, _options


def converted(url='https://example.invalid/source.js', script_type='http-response', engine=''):
    return ('#!name=Demo\n#!desc=Source help\n[Rule]\nDOMAIN,ads.example.invalid,REJECT\n'
            '[Script]\nOriginal = type=' + script_type + ',pattern=(?i)^https://example.invalid/native,'
            'requires-body=true,binary-body-mode=true,timeout=30,argument="x=1&y=2",script-path=' + url + engine + '\n'
            '[MITM]\nhostname = %APPEND% example.invalid\n')


class LoonScriptsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.url = 'https://example.invalid/demo.plugin'
        self.entries = [{'url': self.url, 'name': 'Demo.sgmodule', 'overrides': {'name': '净化'}}]
        self.original = {self.url: '#!name=Loon\n[Script]\nresponse if ${url} ~= /native/ then script("source.js")\n'}
        self.native = {self.url: converted()}
        self.body = 'const original=$response.body; $done({status:"HTTP/1.1 404 Not Found",body:original});\n'

    def prepare(self, body=None, entries=None, original=None, native=None):
        return loon.prepare_loon_scripts(entries if entries is not None else self.entries,
                                         original if original is not None else self.original,
                                         native if native is not None else self.native,
                                         self.root, lambda urls: {url: self.body if body is None else body for url in urls})

    def owner_path(self, name=loon.OWNERS_FILE):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def test_merged_sources_label_scripts_by_source_file(self):
        first, second, third = ('https://example.invalid/a/SamsClub.plugin', 'https://example.invalid/b/Starbucks.plugin',
                                'https://example.invalid/c/Starbucks.plugin')
        line = converted().split('[Script]\n')[1].split('\n')[0]
        two = converted().replace(line, line + '\n' + line.replace('Original', 'Other'))
        entries = [{'url': first, 'name': 'Merged.sgmodule', 'overrides': {'name': '合集'}},
                   {'url': second, 'name': 'Merged.sgmodule', 'overrides': {}}]
        plan = self.prepare(entries=entries, original={first: 'x', second: 'x'}, native={first: converted(), second: two})
        labels = lambda url: [row.split('=', 1)[0].strip()
                              for row in parse_module(plan.source_text(url, 'Merged.sgmodule', ''))[1]['Script']]
        self.assertEqual(labels(first), ['SamsClub'])
        self.assertEqual(labels(second), ['Starbucks_1', 'Starbucks_2'])
        # Sources sharing a file stem cannot be told apart, so the title counter remains.
        entries[0]['url'] = third
        plan = self.prepare(entries=entries, original={third: 'x', second: 'x'}, native={third: converted(), second: two})
        self.assertEqual(labels(third) + labels(second), ['合集_1', '合集_2', '合集_3'])

    def test_status_adapters_keep_source_verbatim_and_native_binary_options(self):
        plan = self.prepare()
        text = plan.source_text(self.url, 'Demo.sgmodule', '')
        options = _options(parse_module(text)[1]['Script'][0].split('=', 1)[1], ',')
        self.assertIn('净化_1 = ', text)
        self.assertEqual(options['script-path'], loon.RAW_SCRIPT_BASE + 'demo.js')
        self.assertEqual(options['binary-body-mode'], 'true')
        self.assertEqual(options['requires-body'], 'true')
        self.assertEqual(options['timeout'], '30')
        self.assertEqual(options['argument'], 'x=1&y=2')
        bundle = plan.scripts['Surge/Module/Scripts/demo.js']
        self.assertEqual(bundle.split('// BEGIN UPSTREAM SOURCE\n')[1].split('\n// END UPSTREAM SOURCE')[0], self.body)
        self.assertNotIn('createQxRuntime', bundle)
        self.assertNotIn('utf8Text', bundle)
        self.assertFalse((self.root / loon.OWNERS_FILE).exists())
        self.assertEqual(plan.sources[self.url], text)
        self.assertEqual(self.native[self.url], converted())

    def test_proven_shared_body_scripts_keep_upstream_url_and_webapis_select_webview(self):
        source = '$done({body:new TextDecoder().decode($response.body)});'
        plan = self.prepare(source)
        self.assertEqual(plan.scripts, {})
        text = plan.source_text(self.url, 'Demo.sgmodule', '')
        self.assertIn('script-path=https://example.invalid/source.js', text)
        self.assertIn('engine=webview', text)
        self.assertIn('binary-body-mode=true', text)
        with self.assertRaisesRegex(ValueError, 'explicit script engine'):
            self.prepare(source, native={self.url: converted(engine=',engine=jsc')})
        auto = self.prepare(source, native={self.url: converted(engine=',engine=auto')})
        self.assertEqual(auto.source_text(self.url, 'Demo.sgmodule', '').count('engine='), 1)

    def test_only_provably_unchanged_completions_keep_the_upstream_url(self):
        # Native host objects and aliases are fine: the adapter only replaces $done.
        native = ('const req = $request || {};\nconst res = $response || {};\n'
                  'const text = /[?&]id=([^&]+)/i.exec(String(req.url)) ? "a" : "b";\n'
                  'if (!res.body) {\n  $done({});\n} else if (text) {\n  $done({ body: res.body });\n} else {\n'
                  '  const body = res.body, headers = res.headers;\n  $done({ body, "headers": headers, });\n}\n')
        direct = [native, '$done({});', '$done({url: $request.url.replace(/a/, "b"), headers: {A: [1, 2]}});',
                  'setTimeout(() => $done({body: f(() => ({status: 1}), [3, 4])}), 1);']
        for source in direct:
            with self.subTest(source=source):
                self.assertTrue(loon.needs_no_adapter(source))
                plan = self.prepare(source)
                self.assertEqual(plan.scripts, {})
                self.assertIn('script-path=https://example.invalid/source.js', plan.sources[self.url])
        wrapped = [
            '$done({status: 404, body: ""});', '$done({"status": "HTTP/1.1 200 OK"});',
            '$done({response: {body: ""}});', '$done({body: 1, status: 200});',
            '$done({...$response});', '$done({body: 1, ...extra});', '$done({[key]: 1});',
            '$done({body() { return 1; }});', '$done({get body() { return 1; }});',
            '$done({abort: true});', '$done({policy: "DIRECT"});', '$done({__proto__: extra});',
            '$done();', '$done(result);', '$done($response);', '$done({}, 1);',
            'const finish = $done; finish({status: 404});', 'run($done);', 'typeof $done; $done({});',
            'promise.then($done);', '$done({}); // or $done({status: 404})', '$done({}); log("$done");',
            '$done({body: `text`});', 'work();', '',
        ]
        for source in wrapped:
            with self.subTest(source=source):
                self.assertFalse(loon.needs_no_adapter(source))
        plan = self.prepare(native + '$done({status: 200});\n')
        self.assertEqual(list(plan.scripts), ['Surge/Module/Scripts/demo.js'])
        # One source keeps one decision for every stage that references it.
        staged = converted().replace('[MITM]',
            'Other = type=http-request,pattern=^https://example.invalid/native,'
            'script-path=https://example.invalid/source.js\n[MITM]')
        plan = self.prepare(native, native={self.url: staged})
        self.assertEqual(plan.scripts, {})
        self.assertEqual(plan.sources[self.url].count('script-path=https://example.invalid/source.js'), 2)

    def run_bundle(self, content, context):
        harness = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const results = [], logs = [];
const context = {...input.context, calls: [], console: {log: (...args) => logs.push(args.join(' '))},
  $done: value => { results.push(value); },
};
vm.runInNewContext(input.content, context);
process.stdout.write(JSON.stringify({results, calls: context.calls, logs}));
"""
        run = subprocess.run(['node', '-e', harness],
                             input=json.dumps({'content': content, 'context': context}),
                             text=True, capture_output=True, check=True, timeout=10)
        return json.loads(run.stdout)

    def test_object_switches_and_request_body_guard_are_opt_in(self):
        flags = {'app': '商店:example', 'switch-query': 'object', 'request-body-path': '/search/list'}
        entry = dict(self.entries[0], overrides=flags)
        source = converted().replace('#!name=Demo', '#!name=Demo\n#!arguments=one:true,two:true').replace(
            'argument="x=1&y=2",script-path=https://example.invalid/source.js',
            'script-path=https://example.invalid/source.js,argument=one="{{{one}}}"&two="{{{two}}}"')
        # Even a plain body-only completion needs an adapter for these options.
        js = '$done({body: JSON.stringify($argument)});'
        plan = self.prepare(js, entries=[entry], native={self.url: source})
        script = plan.scripts['Surge/Module/Scripts/demo.js']
        meta, sections, _ = merge_modules([(self.url, plan.sources[self.url], flags)])
        self.assertNotIn('request-body-path', meta)
        self.assertNotIn('switch-query', meta)
        self.assertIn('argument="one={{{商店-one}}}&two={{{商店-two}}}"', sections['Script'][1])
        context = {'$request': {'url': 'https://example.invalid/native'}, '$response': {}}
        for one in ('true', 'false'):
            for two in ('true', 'false'):
                context['$argument'] = f'one={one}&two={two}'
                result = self.run_bundle(script, context)['results'][0]
                self.assertEqual(json.loads(result['body']), {'one': one == 'true', 'two': two == 'true'})
        context['$request']['url'] += '/search/list'
        self.assertEqual(self.run_bundle(script, context)['results'], [{}])
        context['$request']['body'] = '{"keyword":"test"}'
        self.assertEqual(self.run_bundle(script, context)['results'], [result])
        self.assertFalse(self.prepare(js).scripts)

    def test_argument_and_body_adapters_reject_missing_inputs(self):
        for flags, text in [
            ({'switch-query': 'object'}, converted().replace('argument="x=1&y=2",', '')),
            ({'request-body-path': 'bad'}, converted()),
            ({'request-body-path': '/search/list'}, converted(script_type='http-request')),
        ]:
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                self.prepare(entries=[dict(self.entries[0], overrides=flags)], native={self.url: text})

    def dispatch_plan(self, first, second):
        other = 'https://example.invalid/other.js'
        native = converted().replace('requires-body=true,binary-body-mode=true,', '').replace('[MITM]',
            'Second = type=http-request,pattern=^https://example\\.invalid/(b|ambiguous)$,script-path=' + other + '\n'
            'Third = type=http-request,pattern=^https://example\\.invalid/(c|ambiguous)$,'
            'script-path=https://example.invalid/source.js\n'
            'Daily = type=cron,cronexp="0 0 * * *",script-path=' + other + '\n[MITM]')
        plan = loon.prepare_loon_scripts(self.entries, self.original, {self.url: native}, self.root,
                                         lambda urls: {'https://example.invalid/source.js': first, other: second})
        self.assertEqual(plan.sources[self.url].count(loon.RAW_SCRIPT_BASE + 'demo.js'), 4)
        return plan.scripts['Surge/Module/Scripts/demo.js']

    def test_dispatch_selects_one_source_by_label_or_unique_route(self):
        content = self.dispatch_plan(
            "calls.push('one'); $done({status: 'HTTP/1.1 404 Not Found', body: 'one:' + $argument});",
            "calls.push('two'); $done({status: '200', body: 'two:' + $argument});")
        native = 'https://example.invalid/native'
        cases = [
            # The label wins even when the URL belongs to another route.
            ({'$script': {'name': '净化_2'}, '$request': {'url': native}}, 'two', {'response': {'status': 200}}),
            ({'$script': {'name': '净化_1'}, '$request': {'url': native}, '$response': {}}, 'one', {'status': 404}),
            ({'$script': {'name': '净化_4', 'type': 'cron'}}, 'two', {'status': 200}),
            # Without a known label the stage and pattern decide; (?i) ignores case.
            ({'$request': {'url': native}, '$response': {}}, 'one', {'status': 404}),
            ({'$request': {'url': 'HTTPS://EXAMPLE.INVALID/NATIVE'}, '$response': {}}, 'one', {'status': 404}),
            ({'$script': {'name': 'renamed'}, '$request': {'url': 'https://example.invalid/b'}}, 'two',
             {'response': {'status': 200}}),
            ({'$request': {'url': 'https://example.invalid/c'}}, 'one', {'response': {'status': 404}}),
        ]
        for context, selected, shape in cases:
            with self.subTest(context=context):
                actual = self.run_bundle(content, {**context, '$argument': 'user-value'})
                expected = dict(shape)
                (expected.get('response') or expected)['body'] = selected + ':user-value'
                self.assertEqual(actual, {'results': [expected], 'calls': [selected], 'logs': []})
        for context in ({'$request': {'url': 'https://example.invalid/ambiguous'}},
                        # Patterns without the prefix stay case-sensitive, stages do not mix.
                        {'$request': {'url': 'https://example.invalid/B'}},
                        {'$request': {'url': 'https://example.invalid/b'}, '$response': {}},
                        {'$request': {'url': native}},
                        {'$script': {'type': 'cron'}},
                        {'$request': {'url': 'https://example.invalid/unknown'}}):
            with self.subTest(context=context):
                self.assertEqual(self.run_bundle(content, context), {'results': [{}], 'calls': [], 'logs': []})

    def test_synchronous_source_failures_pass_through_exactly_once(self):
        content = self.dispatch_plan(
            "calls.push('one'); decodeURIComponent('%zz'); $done({status: 404});",
            "calls.push('two'); $done({status: 503, body: 'sent'}); throw new TypeError('private ' + $request.url);")
        failed = self.run_bundle(content, {'$request': {'url': 'https://example.invalid/native'}, '$response': {}})
        self.assertEqual(failed, {'results': [{}], 'calls': ['one'],
                                  'logs': ['Script adapter: upstream script threw URIError; passing through']})
        # A failure after completion must not complete the request a second time.
        late = self.run_bundle(content, {'$request': {'url': 'https://example.invalid/b'}})
        self.assertEqual(late['results'], [{'response': {'status': 503, 'body': 'sent'}}])
        self.assertEqual(late['logs'], ['Script adapter: upstream script threw TypeError; passing through'])
        thrown = self.dispatch_plan("throw {name: 'private data', message: $request.url};", '$done({status: 1});')
        odd = self.run_bundle(thrown, {'$request': {'url': 'https://example.invalid/c'}})
        self.assertEqual(odd, {'results': [{}], 'calls': [],
                               'logs': ['Script adapter: upstream script threw Error; passing through']})

    def test_multiple_execution_stages_use_one_bundle_and_unique_labels(self):
        native = converted().replace('[MITM]',
            'Other = type=http-request,pattern=^https://example.invalid/native,'
            'script-path=https://example.invalid/source.js\n[MITM]')
        plan = self.prepare(native={self.url: native})
        self.assertEqual(len(plan.scripts), 1)
        text = plan.source_text(self.url, 'Demo.sgmodule', '')
        self.assertIn('净化_1 = type=http-response', text)
        self.assertIn('净化_2 = type=http-request', text)
        self.assertEqual(plan.scripts['Surge/Module/Scripts/demo.js'].count('// BEGIN UPSTREAM SOURCE\n'), 1)

    def test_quoted_arguments_and_grouped_patterns_do_not_create_fake_options(self):
        native = converted().replace('argument="x=1&y=2"',
            'argument="x=1,script-path=literal,engine=jsc,pattern=literal"')
        native = native.replace('pattern=(?i)^https://example.invalid/native',
            'pattern=(?i)^https://example.invalid/(?:native,script-path=literal){1,3}')
        plan = self.prepare('const data=new TextDecoder().decode($response.body);$done({status:404,body:data});',
                            native={self.url: native})
        text = plan.sources[self.url]
        self.assertIn('argument="x=1,script-path=literal,engine=jsc,pattern=literal"', text)
        options = loon.parse_script_options(parse_module(text)[1]['Script'][0].split('=', 1)[1])
        self.assertEqual(options['argument'], 'x=1,script-path=literal,engine=jsc,pattern=literal')
        self.assertEqual(options['engine'], 'webview')
        self.assertEqual(options['script-path'], loon.RAW_SCRIPT_BASE + 'demo.js')
        self.assertEqual(options['pattern'], '(?i)^https://example.invalid/(?:native,script-path=literal){1,3}')

    def test_original_native_sources_are_not_fetched_or_rewritten(self):
        url = 'https://example.invalid/native.sgmodule'
        entries = [{'url': url, 'name': 'Native.sgmodule', 'overrides': {}}]
        with patch.object(loon, '_validate_script') as validate:
            plan = loon.prepare_loon_scripts(entries, {url: converted()}, {url: converted()}, self.root,
                                             lambda urls: self.fail('native source fetched JavaScript'))
        self.assertEqual(plan.source_text(url, 'Native.sgmodule', converted()), converted())
        self.assertEqual(plan.scripts, {})
        validate.assert_not_called()
        # The no-Loon stage is a no-op even for a native-only batch whose
        # caller has not needed to resolve target names at this stage yet.
        native_only = loon.prepare_loon_scripts([{'url': url}], {url: converted()}, {url: converted()},
                                                self.root, lambda urls: self.fail('unexpected download'))
        self.assertEqual(native_only.scripts, {})

    def test_global_response_field_is_not_a_global_object_reference(self):
        source = ('const data = {items: [], global: {hasMore: true}}; '
                  'if (data?.global) data.global.hasMore = false; $done({body: JSON.stringify(data)});')
        self.assertFalse(loon._script_features(source, 'fixture'))
        for expression in ('global', 'global.value', 'data[global]', '{global}', 'ok ? global : data',
                           'data.constructor', 'globalThis', 'data.global.$unknown'):
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                loon._script_features('const value = ' + expression + ';', 'fixture')

    def test_unknown_apis_dynamic_globals_and_invalid_sources_fail_before_writes(self):
        for source in ['$loon.sendMessage("x");$done({});', '$task.fetch({});$done({});',
                       'globalThis.$done({status:404});', 'eval("$done({})");',
                       '$done({body:`unproved template`});', '<html>upstream error</html>', 'const = ;']:
            with self.subTest(source=source), self.assertRaises((ValueError, RuntimeError)):
                self.prepare(source)
            self.assertFalse((self.root / loon.OWNERS_FILE).exists())
            self.assertFalse((self.root / 'Surge/Module/Scripts/demo.js').exists())
        harmless = '$done({body:$response.body}); // $loon TextDecoder\n'
        # Comments must not be interpreted as unsupported APIs or WebAPI use.
        self.assertEqual(self.prepare(harmless).scripts, {})
        self.assertNotIn('engine=webview', self.prepare(harmless).sources[self.url])

    def test_inputs_and_lowercase_path_collisions_are_checked_before_writing(self):
        plan = self.prepare()
        plan.validate_inputs(self.root, self.entries, self.original)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            plan.validate_inputs(self.root, self.entries, {self.url: 'changed'})
        with self.assertRaisesRegex(ValueError, 'converted sources'):
            plan.validate_inputs(self.root, self.entries, self.original, {self.url: 'changed'})
        entries = self.entries + [{**self.entries[0], 'name': 'nested/demo.sgmodule'}]
        with self.assertRaisesRegex(ValueError, 'basenames collide'):
            self.prepare(entries=entries)
        manual = self.root / 'Surge/Module/Scripts/demo.js'
        manual.parent.mkdir(parents=True)
        manual.write_text('// handwritten\n')
        with self.assertRaisesRegex(ValueError, 'local edits'):
            self.prepare()
        self.assertEqual(manual.read_text(), '// handwritten\n')

    def test_qx_and_native_label_collisions_fail_in_preparation(self):
        self.owner_path('.github/scripts/state/qx_scripts_owned.json').write_text(json.dumps({
            'version': 1, 'files': {'Surge/Module/Scripts/demo.js': '0' * 64},
        }))
        with self.assertRaisesRegex(ValueError, 'QX generated-script basenames collide'):
            self.prepare()
        self.owner_path('.github/scripts/state/qx_scripts_owned.json').unlink()
        url = 'https://example.invalid/native.sgmodule'
        entries = self.entries + [{'url': url, 'name': 'Demo.sgmodule', 'overrides': {}}]
        native = {**self.native, url: converted().replace('Original =', '净化_1 =')}
        with self.assertRaisesRegex(ValueError, 'labels collide'):
            self.prepare(entries=entries, original={**self.original, url: native[url]}, native=native)

    def test_ownership_cleanup_never_removes_edited_or_unowned_scripts(self):
        plan = self.prepare()
        plan.write_scripts()
        plan.finish()
        target = self.root / 'Surge/Module/Scripts/demo.js'
        registry = json.loads(self.owner_path().read_text())
        self.assertEqual(registry['files'][target.relative_to(self.root).as_posix()], hashlib.sha256(target.read_bytes()).hexdigest())
        empty = self.prepare(entries=[], original={}, native={})
        empty.finish()
        self.assertFalse(target.exists())
        plan = self.prepare()
        plan.write_scripts(); plan.finish()
        target.write_text(target.read_text() + '// local edit\n')
        unowned = target.with_name('manual.js'); unowned.write_text('// keep\n')
        self.prepare(entries=[], original={}, native={}).finish()
        self.assertTrue(target.exists())
        self.assertTrue(unowned.exists())
        self.assertEqual(json.loads(self.owner_path().read_text())['files'], {})

    def test_symlinks_and_invalid_ownership_are_rejected(self):
        registry = self.owner_path()
        outside = self.root / 'external.json'; outside.write_text('{"version":1,"files":{}}')
        registry.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, 'Unsafe Loon'):
            self.prepare()
        registry.unlink()
        registry.write_text(json.dumps({'version': 1, 'files': {'../outside.js': '0' * 64}}))
        with self.assertRaisesRegex(ValueError, 'ownership path'):
            self.prepare()

    def test_repeat_generation_is_deterministic_and_respects_modified_owned_files(self):
        plan = self.prepare(); plan.write_scripts(); plan.finish()
        again = self.prepare()
        self.assertEqual(plan.scripts, again.scripts)
        self.assertEqual(plan.converted_by_target, again.converted_by_target)
        path = self.root / 'Surge/Module/Scripts/demo.js'
        changed = path.read_text() + '// modified\n'; path.write_text(changed)
        with self.assertRaisesRegex(ValueError, 'local edits'):
            self.prepare('const body=$response.body;$done({status:404,body});')
        self.assertEqual(path.read_text(), changed)


if __name__ == '__main__':
    unittest.main()
