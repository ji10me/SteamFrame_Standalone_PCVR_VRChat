#!/usr/bin/env python3
"""A/B performance testing on the Steam Frame: is a candidate build faster than the installed one?

Run it on the headset from a copy of the tools/ directory. docs/PERFORMANCE_TESTING.md has the whole
procedure; in short:

    python3 perf_ab.py add mine --fex runtime.tar.xz   stage a candidate (FEX, DXVK, mf.dll, the GStreamer
                                                       plugin, or a whole kit)
    python3 perf_ab.py build-micro                     compile the x86-64 microbenchmark
    python3 perf_ab.py micro                           microbenchmarks under the installed FEX and every candidate
    python3 perf_ab.py ingame                          VRChat in a private instance: installed build and candidates
    python3 perf_ab.py summarize --markdown            numbers to paste into a pull request

The installed release is the baseline. A candidate is put into it for the length of a run and the
original comes back afterwards, byte for byte. "apply NAME" does the same by hand, "restore" undoes it
(also after a run that was killed hard) and "status" shows where things stand.
"""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import lzma
import os
import platform
import shutil
import signal
import sys
import tarfile
import time
import zipfile
from pathlib import Path
from typing import Iterator, List, Optional

import perf_ab_ingame as ingame
import perf_ab_micro as micro
import perf_ab_release as release
import perf_ab_summary as summary
from perf_ab_common import BASELINE, Aborted, BenchLock, PerfAbError, Refused, vrchat_pids

EXIT_ERROR = 1
EXIT_REFUSED = 2       # a precondition failed; nothing was changed
EXIT_ABORTED = 3       # the headset cannot give valid numbers; what was measured is saved
EXIT_INTERRUPTED = 130

# Unreadable candidate files and archives are reported, not shown as a traceback.
BAD_INPUT = (OSError, tarfile.TarError, zipfile.BadZipFile, lzma.LZMAError)

# How a build is named in the results: each component by the start of the hash of its main file.
COMPONENT_FILES = {
    'FEX': release.FEX_EXECUTABLE,
    'DXVK': release.GROUPS['dxvk'][0],
    'mf.dll': release.MF_KEY,
    'GStreamer plugin': release.GST_KEY,
}


def say(text: str) -> None:
    """One log line with the time of day, flushed so that a detached run's log file is live."""
    print(f'{time.strftime("%H:%M:%S")} {text}', flush=True)


def interrupt_on_termination() -> None:
    """SIGTERM (systemctl stop) and SIGHUP (the ssh session dropped) end a run through its cleanup, like ^C."""
    def handler(signum, frame):
        raise KeyboardInterrupt(f'signal {signum}')

    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, handler)


def microbench_path(work: Path) -> Path:
    return work / 'microbench' / 'fex_microbench'


@dataclasses.dataclass
class Context:
    """The installed release, the staged candidates and this tool's own files."""

    work: Path
    installation: release.Installation
    store: release.VariantStore
    swapper: release.Swapper

    @classmethod
    def open(cls, work: Path) -> 'Context':
        installation = release.Installation.locate()
        store = release.VariantStore(work / 'variants')
        return cls(work, installation, store, release.Swapper(installation, store))

    @property
    def bench_lock(self) -> BenchLock:
        return BenchLock(self.work / 'bench.lock')

    @property
    def power_state(self) -> Path:
        return self.work / 'power-state.json'


def describe(hashes: dict) -> str:
    """The components that `hashes` (release-relative file -> sha256) covers, as "FEX 6f057a2b, mf.dll 74fd1c86"."""
    return ', '.join(f'{label} {hashes[key][:8]}' for label, key in COMPONENT_FILES.items() if key in hashes)


def run_meta(context: Context, names: List[str]) -> dict:
    """What every result records about the machine and the builds measured (each file by its sha256)."""
    baseline = context.swapper.baseline_hashes()
    variants = [{'name': BASELINE, 'description': describe(baseline), 'files': baseline}]
    for name in names:
        hashes = context.store.load(name).hashes()
        variants.append({'name': name, 'description': describe(hashes), 'files': hashes})
    return {'release': context.installation.release.name, 'version': context.installation.version,
            'kernel': platform.release(), 'machine': platform.machine(), 'command': ' '.join(sys.argv[1:]),
            'variants': variants}


def choose_candidates(context: Context, requested: List[str], needs: Optional[str] = None) -> List[str]:
    """The candidates to run: the requested ones, otherwise every staged one.

    `needs` is a release-relative file the test is about (the FEX executable for the microbenchmarks):
    staged candidates without it are skipped, but naming one that lacks it is an error.
    """
    chosen = []
    for name in dict.fromkeys(requested) or context.store.names():
        if needs and needs not in context.store.load(name).files:
            if requested:
                raise Refused(f'{name!r} does not replace {needs}, so this test has nothing to compare')
            continue
        chosen.append(name)
    if not chosen:
        raise Refused('no candidate to compare with the installed build; stage one with "add NAME --fex ..." first')
    return chosen


def print_report(directory: Path, markdown: bool = False) -> None:
    report = summary.build_report(summary.load_results(directory))
    print()
    print(summary.render_markdown(report) if markdown else summary.render_text(report), end='')
    print(f'results: {directory}')


@contextlib.contextmanager
def result_directory(work: Path, kind: str) -> Iterator[Path]:
    """A new result directory. One that ends up with no runs is deleted, one with runs is summarised."""
    directory = summary.new_result_directory(work, kind)
    try:
        yield directory
    finally:
        if (directory / 'runs.jsonl').is_file():
            try:
                print_report(directory)
            except PerfAbError as error:  # never hide what ended the run
                say(f'no summary: {error}')
        else:
            shutil.rmtree(directory, ignore_errors=True)


# --- candidates and the installed release ---------------------------------------------------------------

def candidate_files(args) -> release.Overlay:
    """The files `add` stages: a whole kit, or any of --fex, --dxvk, --mf and --gst."""
    if args.kit:
        if args.fex or args.dxvk or args.mf or args.gst:
            raise Refused('--kit brings its own components; do not combine it with --fex, --dxvk, --mf or --gst')
        return release.read_kit(args.kit)
    overlay: release.Overlay = {}
    if args.fex:
        overlay.update(release.read_fex(args.fex))
    if args.dxvk:
        overlay.update(release.read_dxvk(args.dxvk))
    if args.mf:
        overlay[release.MF_KEY] = args.mf.read_bytes()
    if args.gst:
        overlay[release.GST_KEY] = args.gst.read_bytes()
    return overlay


def command_add(args) -> int:
    context = Context.open(args.work)
    variant = context.store.add(args.name, candidate_files(args), replace=args.replace)
    print(f'staged {variant.name}: {describe(variant.hashes())}')
    for key in variant.files:
        print(f'  {key}')
    return 0


def command_apply(args) -> int:
    context = Context.open(args.work)
    with context.bench_lock:
        result = context.swapper.apply(args.name)
    print(f'applied {result["applied"]}: {len(result["changed"])} file(s) replaced')
    print('run "restore" to put the original back before using the headset normally')
    return 0


def command_restore(args) -> int:
    """Put back the files and the power setting; a failure in one does not stop the other."""
    context = Context.open(args.work)
    failures: List[PerfAbError] = []
    with context.bench_lock:
        try:
            result = context.swapper.restore()
            if result['problems']:
                raise PerfAbError('the installed files do not match runtime.json: ' + '; '.join(result['problems']))
            print(f'restored {len(result["files"])} file(s)' if result['restored']
                  else 'nothing to restore: the installed release is original')
        except PerfAbError as error:
            failures.append(error)
        try:
            if ingame.release_leftover_power(context.power_state, say):
                print('power setting restored')
        except PerfAbError as error:
            failures.append(error)
    for error in failures[1:]:
        print(f'error: {error}', file=sys.stderr)
    if failures:
        raise failures[0]
    return 0


def command_status(args) -> int:
    context = Context.open(args.work)
    problems = context.installation.problems()
    print(f'release      {context.installation.release.name} (version {context.installation.version or "unknown"})')
    print('state        ' + ('MODIFIED: a candidate is applied; "restore" puts the original back'
                            if context.swapper.modified() else 'original: nothing applied'))
    print('consistency  ' + ('ok: every file matches runtime.json' if not problems else 'BROKEN: ' + '; '.join(problems)))
    print(f'VRChat       {"RUNNING" if vrchat_pids() else "not running"}')
    print('power        ' + ('CHANGED by a run that did not finish; "restore" undoes it'
                            if context.power_state.exists() else 'untouched'))
    print(f'candidates   {", ".join(context.store.names()) or "none staged"}')
    return 0


# --- microbenchmarks and in-VR runs ---------------------------------------------------------------------

def command_build_micro(args) -> int:
    output = microbench_path(args.work)
    command, digest = micro.build_microbench(output)
    print(' '.join(command))
    print(f'built {output}\nsha256 {digest}')
    return 0


def command_micro(args) -> int:
    context = Context.open(args.work)
    names = choose_candidates(context, args.variant, needs=release.FEX_EXECUTABLE)
    settings = micro.MicroSettings(bench=microbench_path(args.work), cpus=micro.parse_cpus(args.cpus), rounds=args.rounds)
    builds = [micro.FexBuild(BASELINE, context.swapper.original_file(release.FEX_EXECUTABLE))]
    builds += [micro.FexBuild(name, context.store.load(name).path(release.FEX_EXECUTABLE)) for name in names]
    interrupt_on_termination()
    with context.bench_lock, result_directory(args.work, 'micro') as directory:
        writer = summary.ResultWriter(directory, 'micro')
        writer.write_meta(**run_meta(context, names))
        micro.MicroBench(builds, settings, writer, args.work / 'scratch', log=say).run()
    return 0


def command_ingame(args) -> int:
    context = Context.open(args.work)
    world = ingame.resolve_world(args.world)
    names = choose_candidates(context, args.variant)
    interrupt_on_termination()
    with context.bench_lock, result_directory(args.work, 'ingame') as directory:
        power = ingame.PowerKeeper(ingame.VrCmd(), context.power_state, say)
        ingame.pin_controller()
        writer = summary.ResultWriter(directory, 'ingame')
        writer.write_meta(**run_meta(context, names))
        installation = context.installation
        ingame.Bench(installation.log_dir, lambda: ingame.read_openvr_stats(installation.stats_tool), context.swapper,
                     writer, world, [BASELINE, *names], args.rounds, region=args.region, power=power,
                     uncovered=args.uncovered, log=say,
                     sensors=lambda: ingame.read_sensors(installation.gaze_path)).run()
    return 0


def command_summarize(args) -> int:
    if args.result:
        directory = Path(args.result)
        print_report(directory if directory.is_dir() else args.work / 'results' / args.result, args.markdown)
        return 0
    shown = 0
    for kind in ('micro', 'ingame'):
        try:
            print_report(summary.newest_result(args.work, kind), args.markdown)
            shown += 1
        except PerfAbError:
            continue
    if not shown:
        raise Refused(f'no results under {args.work / "results"}; run "micro" or "ingame" first')
    return 0


# --- command line ---------------------------------------------------------------------------------------

def rounds_argument(text: str) -> int:
    rounds = int(text)
    if rounds < 1:
        raise argparse.ArgumentTypeError('must be at least 1')
    return rounds


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='perf_ab.py', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--work', type=Path, metavar='DIR',
                        default=Path(os.environ.get('SFVR_PERF_BENCH') or Path.home() / 'sfvr-perf-bench'),
                        help='where candidates, results and logs live (default: $SFVR_PERF_BENCH or ~/sfvr-perf-bench); '
                             'goes before the command')
    commands = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')

    def command(name: str, handler, text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=text, description=text)
        sub.set_defaults(handler=handler)
        return sub

    def runs(sub: argparse.ArgumentParser) -> None:
        sub.add_argument('--variant', action='append', default=[], metavar='NAME',
                         help='a candidate to run (repeatable; default: all staged)')
        sub.add_argument('--rounds', type=rounds_argument, default=3)

    sub = command('add', command_add, 'stage a candidate: the files that replace the installed ones')
    sub.add_argument('name', help='letters, digits, . _ - (up to 32); "baseline" is taken')
    sub.add_argument('--fex', type=Path, metavar='PATH', help='FEX build: runtime.tar.xz, or an unpacked directory')
    sub.add_argument('--dxvk', type=Path, nargs='+', metavar='PATH', help='a directory with d3d11.dll and dxgi.dll, or the two files')
    sub.add_argument('--mf', type=Path, metavar='PATH', help='mf.dll')
    sub.add_argument('--gst', type=Path, metavar='PATH', help='libgstvideo4linux2.so')
    sub.add_argument('--kit', type=Path, metavar='PATH', help='a whole kit: frame-payload.zip or its unpacked directory')
    sub.add_argument('--replace', action='store_true', help='overwrite a candidate of the same name')

    sub = command('apply', command_apply, 'put a candidate into the installed release until "restore"')
    sub.add_argument('name')
    command('restore', command_restore, 'put the installed release (and the power setting) back exactly as it was')
    command('status', command_status, 'show whether the installed release is original, and what is staged')

    command('build-micro', command_build_micro, 'compile the x86-64 microbenchmark with an x86-64 gcc or clang')
    sub = command('micro', command_micro, 'run the microbenchmarks under the installed FEX and every candidate FEX')
    runs(sub)
    sub.add_argument('--cpus', default=','.join(map(str, micro.DEFAULT_CPUS)),
                     help='CPUs to pin to (6 is an A720 outside the 0-4 that SteamVR uses, 7 the X4)')

    sub = command('ingame', command_ingame, 'launch VRChat into a private instance for every build, in rotating order, and sample it')
    runs(sub)
    sub.add_argument('--world', default=ingame.DEFAULT_WORLD, metavar='WORLD',
                     help=f'{", ".join(ingame.WORLD_PRESETS)} or a wrld_ id (default: {ingame.DEFAULT_WORLD})')
    sub.add_argument('--region', choices=ingame.REGIONS, default=ingame.DEFAULT_REGION)
    sub.add_argument('--uncovered', action='store_true',
                     help='the headset lies unworn with its presence sensor open, so DFR stays off and everything '
                          'renders at full rate')

    sub = command('summarize', command_summarize, 'medians, spread and change against the baseline')
    sub.add_argument('result', nargs='?', help='a result directory (default: the newest micro and ingame results)')
    sub.add_argument('--markdown', action='store_true', help='tables for a pull request')
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(args)
    except Refused as error:
        print(f'refused: {error}', file=sys.stderr)
        return EXIT_REFUSED
    except Aborted as error:
        print(f'aborted ({error.code}): {error}', file=sys.stderr)
        return EXIT_ABORTED
    except (PerfAbError, *BAD_INPUT) as error:
        print(f'error: {error}', file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print('interrupted', file=sys.stderr)
        return EXIT_INTERRUPTED


if __name__ == '__main__':
    sys.exit(main())
