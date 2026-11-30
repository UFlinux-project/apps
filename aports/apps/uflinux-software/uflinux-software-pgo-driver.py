#!/usr/bin/env python3
"""Test the PGO+BOLT orchestration without compiling, profiling or a display.

The build script is the part of this pipeline that can be wrong in a way a build machine only
finds out three quarters of the way through a native build, on one architecture, after every
crate has compiled twice. So the sequence is tested here instead, against a `cargo` that does not
compile and a workload that does not paint: that the stages happen in the order that matters,
that the flags BOLT and LLVM need are the ones actually passed to the compiler, that a stage
which measured nothing stops the build, and that the rewritten executables are the only thing
published.

It runs on every architecture, including the two that never do a PGO build - the script under
test is what those builds would have run, and it is worth knowing it is right either way.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
DRIVER = HERE / 'uflinux-software-pgo-build.sh'
BINARIES = ['uflinux-software-refresh', 'uflinux-software']
# python3 is deliberately absent: the mocks are python, and they resolve their interpreter from
# PATH, so mocking it would mean a tool that runs itself and does nothing.
TOOLS = ['cargo', 'cargo-pgo', 'llvm-bolt', 'merge-fdata', 'labwc', 'dbus-run-session',
         'gdbus', 'gapplication', 'timeout', 'rustc', 'id']

# One file, installed under each tool's name, answering only what the build script asks it.
MOCK = '''#!/usr/bin/env python3
import json, os, pathlib, sys

log = pathlib.Path(os.environ['TEST_LOG'])
tool = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
flags = os.environ.get('RUSTFLAGS', '')


def fail(message):
    sys.stderr.write(tool + ': ' + message + '\\n')
    sys.exit(3)


if tool == 'rustc':
    print('host: ' + os.environ['TEST_HOST'])
elif tool == 'id':
    print(os.environ['TEST_UID'])
elif tool == 'cargo':
    # Asserted here, in the child, because what matters is what the real compiler was asked to
    # do: BOLT 22 misreads a legacy Rust symbol without the v0 mangling, rewrites RELR addends
    # wrongly, and on musl/aarch64 never flushes at all without the fini workaround.
    if '-Csymbol-mangling-version=v0' not in flags:
        fail('RUSTFLAGS lost the v0 mangling: ' + flags)
    if '-Clink-arg=-Wl,-z,nopack-relative-relocs' not in flags:
        fail('RUSTFLAGS lost nopack-relative-relocs: ' + flags)
    if ('-z,pack-relative-relocs' in flags and
            flags.index('-z,nopack-relative-relocs') < flags.index('-z,pack-relative-relocs')):
        fail('the packaging flag comes last, so BOLT would still see RELR: ' + flags)
    if ('-Clink-arg=-Wl,-fini,0' in flags) != (os.environ['TEST_FINI'] == '1'):
        fail('-Wl,-fini,0 on the wrong target: ' + flags)
    record = {'args': args, 'train_refresh': os.environ.get('UFLINUX_SOFTWARE_TRAIN_REFRESH'),
              'profile': os.environ.get('LLVM_PROFILE_FILE'),
              'data': os.environ.get('UFLINUX_SOFTWARE_DATA_DIR')}
    if args[:2] == ['pgo', 'info']:
        pass
    elif args[:1] == ['pgo']:
        rest = args[args.index('--') + 1:]

        def value(option):
            return rest[rest.index(option) + 1]

        step = 'optimize' if 'optimize' in args else 'build'
        suffix = {'build': '', 'optimize': '-bolt-optimized'}[step]
        if step == 'build' and 'bolt' in args[:3]:
            suffix = '-bolt-instrumented'
        binary = (pathlib.Path(value('--target-dir')) / value('--target') / 'release' /
                  (value('--bin') + suffix))
        binary.parent.mkdir(parents=True, exist_ok=True)
        binary.write_text('#!mock\\n')
        binary.chmod(0o755)
        record['binary'] = str(binary)
    else:
        fail('not a cargo-pgo call: ' + repr(args))
    with log.open('a') as handle:
        handle.write(json.dumps(record) + '\\n')
'''

# The stand-in workload: records what it was asked to train and leaves a profile behind, which is
# the only difference the build script can see between a stage that worked and one that did not.
TRAIN = '''#!/bin/sh
binary=$1
name=$(basename "$binary")
name=${name%-bolt-optimized}
name=${name%-bolt-instrumented}
work=$(dirname "$(dirname "$(dirname "$binary")")")
printf '{"train":"%s","seeder":"%s"}\\n' "$binary" "${UFLINUX_SOFTWARE_TRAIN_REFRESH-}" \\
	>>"$TEST_LOG"
if [ "$TEST_TRAIN" = profiles ]; then
	if [ -n "${LLVM_PROFILE_FILE-}" ]; then
		profile=$(printf '%s' "$LLVM_PROFILE_FILE" | sed 's/%m/0/; s/%p/1/')
		mkdir -p "$(dirname "$profile")"
		printf 'x' >"$profile"
	else
		mkdir -p "$work/bolt-profiles/$name"
		printf 'x' >"$work/bolt-profiles/$name/run.fdata"
	fi
fi
'''


def run(case, host='x86_64-unknown-linux-musl', target=None, env=None, skip=''):
    """Runs the build script against the mocks: returns status, transcript, target dir."""
    root = Path(case.enterContext(tempfile.TemporaryDirectory()))
    workspace = root / 'workspace'
    (workspace / 'data').mkdir(parents=True)
    (workspace / 'Cargo.toml').write_text('[workspace]\n')
    (workspace / 'data' / 'aliases.json').write_text('{}')
    fake = root / 'bin'
    fake.mkdir()
    for name in TOOLS:
        if name == skip:
            continue
        tool = fake / name
        tool.write_text(MOCK)
        tool.chmod(0o755)
    train = fake / 'train.sh'
    train.write_text(TRAIN)
    train.chmod(0o755)
    (root / 'log').touch()
    environment = {
        'PATH': str(fake) + ':/usr/bin:/bin',
        'TEST_LOG': str(root / 'log'),
        'TEST_HOST': host,
        'TEST_UID': '1000',
        'TEST_TRAIN': 'profiles',
        'TEST_FINI': '1' if host.startswith('aarch64') else '0',
        'UFLINUX_SOFTWARE_PGO_TRAIN': str(train),
        'CARGO_TARGET_DIR': str(root / 'target'),
        # What abuild passes on Alpine, which the pipeline has to override rather than drop.
        'RUSTFLAGS': '-Clink-arg=-Wl,-z,pack-relative-relocs',
    }
    environment.update(env or {})
    built = subprocess.run(['sh', str(DRIVER), target or host, str(workspace)],
                           capture_output=True, text=True, env=environment)
    transcript = [json.loads(line) for line in (root / 'log').read_text().splitlines()]
    return built, transcript, root / 'target'


class Pipeline(unittest.TestCase):
    def setUp(self):
        if not DRIVER.is_file():
            self.fail('missing ' + str(DRIVER))

    def stages(self, transcript, name):
        """The binaries one package's stages were run against, in order."""
        expected = {name, name + '-bolt-instrumented', name + '-bolt-optimized'}
        return [record.get('binary') or record.get('train') for record in transcript
                if Path(record.get('binary') or record.get('train') or '.').name in expected]

    def test_every_stage_of_both_binaries_in_order(self):
        built, transcript, target = run(self)
        self.assertEqual(built.returncode, 0, built.stderr)
        release = str(target / 'pgo-bolt' / 'x86_64-unknown-linux-musl')
        for name in BINARIES:
            directory = release + '/' + name + '/x86_64-unknown-linux-musl/release/'
            self.assertEqual(
                self.stages(transcript, name),
                [directory + name, directory + name,
                 directory + name + '-bolt-instrumented',
                 directory + name + '-bolt-instrumented',
                 directory + name + '-bolt-optimized', directory + name + '-bolt-optimized'],
                'build, train, bolt build, train, optimize, train - and that last one is the '
                'check that the rewritten binary still does its job before it is published')

    def test_the_rewritten_binaries_are_what_gets_published(self):
        built, _, target = run(self)
        self.assertEqual(built.returncode, 0, built.stderr)
        for name in BINARIES:
            published = target / 'release' / name
            self.assertTrue(published.is_file(), name + ' was not published')
            self.assertEqual(published.read_text(), '#!mock\n',
                             'what lands in release/ is the BOLT-optimized build')

    def test_the_helper_is_left_out(self):
        built, transcript, _ = run(self)
        self.assertEqual(built.returncode, 0, built.stderr)
        self.assertNotIn('uflinux-software-system', json.dumps(transcript),
                         'the helper is built plainly: it needs root and a system bus to do '
                         'anything, so its training run would be argument parsing')

    def test_the_gui_is_seeded_with_the_refresh_of_its_own_stage(self):
        built, transcript, target = run(self)
        self.assertEqual(built.returncode, 0, built.stderr)
        stage = str(target / 'pgo-bolt' / 'x86_64-unknown-linux-musl')
        self.assertEqual(
            [record['seeder'] for record in transcript
             if '/uflinux-software/' in record.get('train', '')],
            [stage + '/uflinux-software-refresh/x86_64-unknown-linux-musl/release/'
             'uflinux-software-refresh' + suffix
             for suffix in ['', '-bolt-instrumented', '-bolt-optimized']],
            'the GUI workload seeds its catalogue with the refresh of the stage it is in, so the '
            'two profiles describe builds that were instrumented the same way')

    def test_a_stage_that_measured_nothing_fails_the_build(self):
        built, _, _ = run(self, env={'TEST_TRAIN': 'silent'})
        self.assertNotEqual(built.returncode, 0)
        self.assertIn('produced no profiles', built.stderr,
                      'a killed process and a stage that measured nothing must not both look '
                      'like a successful build')

    def test_the_alias_table_of_the_source_tree_is_the_one_the_training_run_reads(self):
        built, transcript, _ = run(self)
        self.assertEqual(built.returncode, 0, built.stderr)
        data = {record['data'] for record in transcript if record.get('data')}
        self.assertEqual(len(data), 1, 'exported once, before the first stage')
        self.assertTrue(next(iter(data)).endswith('/workspace/data'),
                        'the classifier decides what an application is from the alias table '
                        'that ships in this package, not from a copy')

    def test_aarch64_musl_gets_the_fini_array_workaround(self):
        built, _, _ = run(self, host='aarch64-unknown-linux-musl')
        self.assertEqual(built.returncode, 0, built.stderr)

    def test_an_architecture_without_a_runner_is_refused(self):
        built, transcript, _ = run(self, target='riscv64-unknown-linux-musl')
        self.assertEqual(built.returncode, 2)
        self.assertIn('x86_64 or aarch64', built.stderr)
        self.assertEqual(transcript, [], 'refused before it asked the compiler for anything')

    def test_a_cross_build_is_refused(self):
        # The case scripts/build.py drives on ppc64le and riscv64: the toolchain can emit the
        # code, but the training run cannot execute it, and a profile of nothing is worse than
        # no profile - it turns every branch the other way.
        built, transcript, _ = run(self, target='aarch64-unknown-linux-musl')
        self.assertEqual(built.returncode, 2)
        self.assertIn('native build', built.stderr)
        self.assertEqual(transcript, [])

    def test_root_is_refused(self):
        built, _, _ = run(self, env={'TEST_UID': '0'})
        self.assertEqual(built.returncode, 2)
        self.assertIn('ordinary user', built.stderr)

    def test_a_missing_tool_is_named(self):
        built, _, _ = run(self, skip='cargo-pgo')
        self.assertEqual(built.returncode, 2)
        self.assertIn('cargo-pgo', built.stderr, 'the recipe is told what makedepends is missing')


if __name__ == '__main__':
    unittest.main()
