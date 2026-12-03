"""Result storage and reports for the A/B performance kit."""
import json
import math
import re
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Sequence

from perf_ab_common import BASELINE, PerfAbError, append_jsonl, median, utc_stamp, write_json_atomic

RESULT_FORMAT = 'sfvr-perf-ab-results-v1'
MIN_ROUNDS_FOR_SIGNIFICANCE = 6

def new_result_directory(work, kind: str, label: str = '') -> Path:
    label = re.sub(r'[^A-Za-z0-9._-]+', '-', label).strip('-.')[:40]
    base = f'{utc_stamp()}-{kind}' + (f'-{label}' if label else '')
    results = Path(work) / 'results'
    results.mkdir(parents=True, exist_ok=True, mode=0o700)
    for attempt in range(1, 100):
        directory = results / (base if attempt == 1 else f'{base}-{attempt}')
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            continue
        return directory
    raise PerfAbError(f'Cannot create a result directory under {results}')

class ResultWriter:
    def __init__(self, directory, kind: str):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.meta: dict = {'format': RESULT_FORMAT, 'kind': kind}
        self.write_meta()
    def write_meta(self, **updates) -> None:
        self.meta.update(updates)
        write_json_atomic(self.directory / 'meta.json', self.meta)
    def add_run(self, record: dict, samples: Sequence[dict] = ()) -> None:
        record['samples'] = None
        if samples:
            name = f'r{record["round"]}-{record["slot"]}-{record["variant"]}.jsonl'
            (self.directory / 'samples').mkdir(exist_ok=True, mode=0o700)
            for sample in samples:
                append_jsonl(self.directory / 'samples' / name, sample)
            record['samples'] = f'samples/{name}'
        append_jsonl(self.directory / 'runs.jsonl', record)

class Results(NamedTuple):
    directory: Path
    meta: dict
    runs: List[dict]
    def variants(self) -> List[str]:
        names = [entry['name'] for entry in self.meta.get('variants', [])]
        for run in self.runs:
            if run['variant'] not in names:
                names.append(run['variant'])
        return names

def load_results(directory) -> Results:
    directory = Path(directory)
    try:
        meta = json.loads((directory / 'meta.json').read_text(encoding='utf-8'))
        lines = (directory / 'runs.jsonl').read_text(encoding='utf-8').splitlines()
    except (OSError, ValueError) as error:
        raise PerfAbError(f'{directory}: not a result directory ({error})') from error
    runs = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            runs.append(json.loads(line))
        except ValueError as error:
            raise PerfAbError(f'{directory / "runs.jsonl"}: line {number} is damaged ({error})') from error
    return Results(directory=directory, meta=meta, runs=runs)

def newest_result(work, kind: str) -> Path:
    candidates = []
    for directory in Path(work, 'results').glob('*'):
        try:
            meta = json.loads((directory / 'meta.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if meta.get('kind') == kind and (directory / 'runs.jsonl').is_file():
            candidates.append(directory)
    if not candidates:
        raise PerfAbError(f'No {kind} results under {Path(work, "results")}')
    return max(candidates, key=lambda path: path.name)

class Metric(NamedTuple):
    key: str
    label: str
    unit: str
    better: Optional[str]
    decimals: int

METRICS = {m.key: m for m in [
    Metric('seconds', 'time', 's', 'lower', 4),
    Metric('load_s', 'world load, launch to "Finished entering world"', 's', 'lower', 1),
    Metric('frames_per_s', 'frames per second (compositor frame index)', '1/s', 'higher', 2),
    Metric('presents_per_s', 'presents per second', '1/s', 'higher', 2),
    Metric('reprojected_per_s', 'reprojected frames per second', '1/s', 'lower', 2),
    Metric('dropped_per_s', 'dropped frames per second', '1/s', 'lower', 3),
    Metric('client_interval_ms', 'client interval, median', 'ms', 'lower', 2),
    Metric('scene_gpu_ms', 'scene GPU time, median', 'ms', 'lower', 2),
    Metric('compositor_gpu_ms', 'compositor GPU time, median', 'ms', 'lower', 2),
    Metric('cpu_ms_per_frame', 'game CPU time per frame', 'ms', 'lower', 2),
    Metric('cpu_temp_c', 'hottest CPU zone during the window, median', '\u00b0C', None, 1),
    Metric('gpu_mhz', 'GPU clock, median', 'MHz', None, 0),
]}

def _pct(new: float, old: float) -> Optional[float]:
    return None if old == 0 else (new - old) / old * 100

def sign_test_p_value(wins: int, losses: int) -> Optional[float]:
    """Exact two-sided sign test; the caller does not count ties."""
    n = wins + losses
    if n == 0:
        return None
    tail = sum(math.comb(n, k) for k in range(min(wins, losses) + 1)) / 2 ** n
    return min(1.0, 2 * tail)

class Row(NamedTuple):
    series: str
    metric: Metric
    values: Dict[str, Dict[int, float]]

class Comparison(NamedTuple):
    delta_percent: Optional[float]
    paired_delta_percent: Optional[float]
    pairs: int
    better_rounds: Optional[int]
    p_value: Optional[float]
    baseline_spread_percent: Optional[float]

class Report(NamedTuple):
    results: Results
    baseline: str
    variants: List[str]
    rows: List[Row]
    comparisons: Dict[str, List[Comparison]]
    invalid: List[dict]
    valid_runs: Dict[str, int]
    notes: List[str]

def compare(row: Row, baseline: str, candidate: str) -> Comparison:
    base, cand = row.values.get(baseline, {}), row.values.get(candidate, {})
    rounds = sorted(set(base) & set(cand))
    deltas = [d for d in (_pct(cand[r], base[r]) for r in rounds) if d is not None]
    sign = {'lower': -1, 'higher': 1}.get(row.metric.better, 0)
    better = sum((cand[r] - base[r]) * sign > 0 for r in rounds)
    worse = sum((cand[r] - base[r]) * sign < 0 for r in rounds)
    delta = _pct(median(list(cand.values())), median(list(base.values()))) if base and cand else None
    bmed = median(list(base.values())) if base else None
    bspread = ((max(base.values()) - min(base.values())) / abs(bmed) * 100) if bmed else None
    return Comparison(delta, median(deltas) if deltas else None, len(rounds),
                      better if sign else None, sign_test_p_value(better, worse) if sign else None, bspread)

def build_report(results: Results, baseline: Optional[str] = None) -> Report:
    variants = results.variants()
    if baseline:
        if baseline not in variants:
            raise PerfAbError(f'Baseline {baseline!r} is not one of: {", ".join(variants)}')
    elif BASELINE in variants:
        baseline = BASELINE
    elif not variants:
        raise PerfAbError(f'{results.directory}: no runs')
    else:
        baseline = variants[0]
    valid_runs: Dict[str, int] = {v: 0 for v in variants}
    invalid: List[dict] = []
    series_order: List[str] = []
    rows_map: Dict[tuple, Row] = {}
    for run in results.runs:
        series = run.get('series', '')
        if series not in series_order:
            series_order.append(series)
        if not run.get('valid'):
            invalid.append(run)
            continue
        valid_runs[run['variant']] += 1
        for key, value in run.get('metrics', {}).items():
            if value is None:
                continue
            metric = METRICS.get(key) or Metric(key, key, '', None, 3)
            row = rows_map.setdefault((series, key), Row(series, metric, {}))
            row.values.setdefault(run['variant'], {})[run['round']] = float(value)
    order = list(METRICS)
    rows = sorted(rows_map.values(), key=lambda r: (
        series_order.index(r.series), order.index(r.metric.key) if r.metric.key in METRICS else len(order)))
    comparisons = {c: [compare(r, baseline, c) for r in rows] for c in variants if c != baseline}
    notes: List[str] = []
    n_rounds = len({run['round'] for run in results.runs})
    if n_rounds < MIN_ROUNDS_FOR_SIGNIFICANCE:
        notes.append(f'{n_rounds} round(s): fewer than {MIN_ROUNDS_FOR_SIGNIFICANCE}, so no paired comparison '
                     f'can reach p <= 0.05; read the numbers as indications')
    if len(set(valid_runs.values())) > 1:
        notes.append('variants have different numbers of valid runs: '
                     + ', '.join(f'{v} {c}' for v, c in valid_runs.items()))
    if results.meta.get('aborted'):
        notes.append(f'the bench was aborted: {results.meta["aborted"]}')
    return Report(results, baseline, variants, rows, comparisons, invalid, valid_runs, notes)

def _fmt(value: Optional[float], decimals: int) -> str:
    return '-' if value is None else f'{value:.{decimals}f}'

def _fmt_signed(value: Optional[float]) -> str:
    return '-' if value is None else f'{value:+.1f}'.replace('-', '\u2212')

def _fmt_values(values: Optional[Dict[int, float]], decimals: int) -> str:
    if not values:
        return '-'
    text = _fmt(median(list(values.values())), decimals)
    if len(values) > 1:
        text += f' ({_fmt(min(values.values()), decimals)}\u2013{_fmt(max(values.values()), decimals)})'
    return text

def _table_rows(report: Report, candidate: Optional[str]) -> List[List[str]]:
    show_series = len({r.series for r in report.rows}) > 1
    header = ['metric', report.baseline]
    if candidate:
        header += [candidate, '\u0394% median', 'paired \u0394%', 'better in', 'p (sign)', 'base spread %']
    rows = [header]
    for i, row in enumerate(report.rows):
        label = (row.series if row.metric.key == 'seconds' else f'{row.series}: {row.metric.label}') \
            if show_series else row.metric.label
        if row.metric.unit:
            label += f' [{row.metric.unit}]'
        line = [label, _fmt_values(row.values.get(report.baseline), row.metric.decimals)]
        if candidate:
            c = report.comparisons[candidate][i]
            wins = '-' if c.better_rounds is None else f'{c.better_rounds}/{c.pairs}'
            line += [_fmt_values(row.values.get(candidate), row.metric.decimals),
                     _fmt_signed(c.delta_percent), _fmt_signed(c.paired_delta_percent),
                     wins, '-' if c.p_value is None else f'{c.p_value:.3f}', _fmt(c.baseline_spread_percent, 1)]
        rows.append(line)
    return rows

LEGEND = ('Δ% median: change of the medians; paired Δ%: median of the per-round changes; better in: rounds where the '
          'candidate was better; p: exact two-sided sign test; base spread %: (max-min)/median of the baseline, '
          'the noise to compare the change with.')

def _header_facts(report: Report) -> List[str]:
    meta = report.results.meta
    facts = [f'{k} {meta[k]}' for k in ('release', 'version', 'kernel', 'started', 'rounds') if meta.get(k)]
    lines = [' | '.join(facts)] if facts else []
    for entry in meta.get('variants', []):
        lines.append(f'variant {entry["name"]}: {entry.get("description") or ""}'.rstrip())
    lines.append(f'baseline: {report.baseline}')
    return lines

def _excluded(run: dict, vfmt: str = '{}') -> str:
    reasons = '; '.join(run.get('problems') or ['no reason recorded'])
    series = f' [{run["series"]}]' if run.get('series') else ''
    return f'round {run["round"]} {vfmt.format(run["variant"])}{series}: {reasons}'

def render_text(report: Report) -> str:
    meta = report.results.meta
    lines = [f'SFVR performance A/B: {meta.get("kind", "?")}'
             + (f' - world {meta["world"]}' if meta.get('world') else '')]
    lines.extend(_header_facts(report))
    for candidate in list(report.comparisons) or [None]:
        lines.append('')
        if candidate:
            lines.append(f'{candidate} vs {report.baseline}  (valid runs: '
                         f'{report.valid_runs[candidate]} vs {report.valid_runs[report.baseline]})')
        rows = _table_rows(report, candidate)
        widths = [max(len(r[c]) for r in rows) for c in range(len(rows[0]))]
        for n, r in enumerate(rows):
            cells = [r[0].ljust(widths[0])] + [t.rjust(w) for t, w in zip(r[1:], widths[1:])]
            lines.append('  '.join(cells).rstrip())
            if n == 0:
                lines.append('  '.join('-' * w for w in widths))
    if report.invalid:
        lines.extend(['', 'Excluded runs (not in any number):']
                     + [f'  {_excluded(r)}' for r in report.invalid])
    lines.extend(f'note: {note}' for note in report.notes)
    lines.extend(['', LEGEND])
    return '\n'.join(lines) + '\n'

def render_markdown(report: Report) -> str:
    meta = report.results.meta
    lines = [f'#### SFVR performance A/B: {meta.get("kind", "?")}'
             + (f', world `{meta["world"]}`' if meta.get('world') else ''), '']
    lines.extend(f'- {f}' for f in _header_facts(report))
    for candidate in list(report.comparisons) or [None]:
        valid = str(report.valid_runs[report.baseline])
        if candidate:
            valid = f'{report.valid_runs[candidate]} vs {valid}'
        name = f'**{candidate}** vs **{report.baseline}**' if candidate else f'**{report.baseline}**'
        lines.extend(['', f'{name} (valid runs {valid})', ''])
        rows = _table_rows(report, candidate)
        lines.append('| ' + ' | '.join(rows[0]) + ' |')
        lines.append('|' + '|'.join(['---'] + ['---:'] * (len(rows[0]) - 1)) + '|')
        lines.extend('| ' + ' | '.join(r) + ' |' for r in rows[1:])
    if report.invalid:
        lines.extend(['', 'Excluded runs:']
                     + ['- ' + _excluded(r, '`{}`') for r in report.invalid])
    for note in report.notes:
        lines.extend(['', f'> {note}'])
    lines.extend(['', f'_{LEGEND}_'])
    return '\n'.join(lines) + '\n'
