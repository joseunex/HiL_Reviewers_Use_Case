#!/usr/bin/env python3
"""Sensitivity of the control-fidelity metrics (OS, US, TOB) to the parameters of the thermal model of the use case
(Section 7.3 of the paper). Numerical simulation, without the bench. The table of the supplementary material is built
from its output.

The thermal model is the one of the simulated sensor of the use case (ClosedLoopSensor, Gestores/Main.java):
    T[k+1] = T[k] + dt * (Q_reac - u[k] * Q_cool - k_loss * (T[k] - T_amb)),   dt = 1 s, T_init = 78.0
and the control rule is the one of the CEP of the use case: cooling ON when a reading is above 80.0, cooling OFF when
it is below 79.0, one command per reading outside the band. The sensor publishes the temperature with four decimals.
D is the number of seconds (samples) that a decision takes to become effective in the model. D = 1 means that the
new valve state is used in the next update, which is what the bench measures up to 250 nodes.

Part 1 (needs the data of the runs): checks, in the 15 runs of 5, 100 and 250 nodes, that
  a) the model reproduces every published reading from the valve state that the run recorded, and
  b) the simulation of the closed loop with D = 1 reproduces the readings of the analyzed window (last 180 s).
Part 2: one parameter at a time, -20 % and +20 %, for D = 1, 2 and 5 s. The metrics are computed as in the paper,
  over windows of 180 s, and each value is the median over all the windows of a simulated run of one hour.
  It ends with a summary that compares how much the metrics change with the parameters and with the delay.

Usage: python3 analysis/thermal_model_sensitivity.py [data/scalability/esc] [<out.csv>]
"""
import csv, glob, json, os, statistics, sys
from collections import deque

T_MIN, T_MAX = 79.0, 80.0
BASE = dict(q_reac=0.15, q_cool=0.30, k_loss=0.001, t_amb=20.0, t_init=78.0, dt=1.0)
WINDOW = 180          # seconds analyzed in each run of the paper
WARMUP = 600          # samples discarded at the start of each simulated run
HOUR = 3600           # samples of each simulated run after the warm-up


def step(T, cooling, p):
    return T + p['dt'] * (p['q_reac'] - (p['q_cool'] if cooling else 0.0) - p['k_loss'] * (T - p['t_amb']))


def published(T):
    return float('%.4f' % T)          # the sensor publishes String.format("%.4f", T)


def decision(val):
    """Rule of the CEP: True = cooling ON, False = cooling OFF, None = no command."""
    return True if val > T_MAX else (False if val < T_MIN else None)


def simulate(p, D, n, T=None, cooling=False, first_state=None):
    """Closed loop for n samples. Returns the published readings and the valve state used in each update."""
    T = p['t_init'] if T is None else T
    queue = deque()
    if first_state is not None:
        cooling = first_state
    vals, states = [], []
    for k in range(n):
        while queue and queue[0][0] <= k:
            cooling = queue.popleft()[1]
        T = step(T, cooling, p)
        v = published(T)
        vals.append(v); states.append(cooling)
        d = decision(v)
        if d is not None:
            queue.append((k + D, d))      # used from the update of sample k + D on
    return vals, states


def fidelity(vals):
    os_ = max(0.0, max(vals) - T_MAX)
    us = max(0.0, T_MIN - min(vals))
    tob = 100.0 * sum(1 for v in vals if v < T_MIN or v > T_MAX) / len(vals)
    return os_, us, tob


# ---------------------------------------------------------------------------------------------------------------------
# Part 1: the simulation against the runs of the bench
# ---------------------------------------------------------------------------------------------------------------------
def load(path):
    t = open(path, encoding='utf-8').read()
    try:
        return json.loads(t)
    except Exception:
        return [json.loads(l) for l in t.splitlines() if l.strip()]


def num(v):
    """Mongo exports 64-bit integers as {high, low}."""
    return v['high'] * 2 ** 32 + (v['low'] % 2 ** 32) if isinstance(v, dict) else v


def check_runs(base, scales=(5, 100, 250)):
    paper = {}
    csv_runs = os.path.join(os.path.dirname(os.path.abspath(base)), 'campana_runs_l180.csv')
    if os.path.exists(csv_runs):
        for r in csv.DictReader(open(csv_runs, encoding='utf-8')):
            paper[r['run']] = r
    print('Part 1. The simulation against the runs of the bench (window = last %d s of readings)' % WINDOW)
    print('run            readings  model vs reading   window  closed loop, D = 1      OS     US    TOB %   as in the paper')
    print('                         (max difference)  samples  (different readings)')
    tot = dict(runs=0, readings=0, window=0, diff=0, worst=0.0, same_metrics=0)
    for run in sorted(glob.glob(os.path.join(base, 'esc_n*_r*'))):
        name = os.path.basename(run)
        nodes = int(name.split('_')[1][1:])
        if nodes not in scales:
            continue
        zf = glob.glob(os.path.join(run, 'raw', 'mongo', '*__Z.json'))
        if not zf:
            print(name, 'no data'); continue
        z = sorted(({'seq': r['seq'], 'tg': num(r['tg']), 'val': float(r['val']), 'on': bool(r['cooling_on'])}
                    for r in load(zf[0])), key=lambda r: r['tg'])
        assert [r['seq'] for r in z] == list(range(len(z))), name + ': readings missing or out of order'
        # a) the model, driven by the recorded valve state, against every published reading
        T = BASE['t_init']; full = []; worst = 0.0
        for r in z:
            T = step(T, r['on'], BASE); full.append(T)
            worst = max(worst, abs(published(T) - r['val']))
        # b) closed loop with D = 1 over the analyzed window, started from the state at the first sample of the window
        t_end = z[-1]['tg']
        i0 = next(i for i, r in enumerate(z) if r['tg'] >= t_end - WINDOW * 1000)
        win = z[i0:]
        d0 = decision(win[0]['val'])
        first_state = win[0]['on'] if d0 is None else d0
        vals, states = simulate(BASE, 1, len(win) - 1, T=full[i0], first_state=first_state)
        diff = sum(1 for (v, s), r in zip(zip(vals, states), win[1:]) if v != r['val'] or s != r['on'])
        m_sim = fidelity([win[0]['val']] + vals)
        m_run = fidelity([r['val'] for r in win])
        same = ''
        if name in paper:
            pr = paper[name]
            ok = (abs(float(pr['OS']) - m_run[0]) < 5e-4 and abs(float(pr['US']) - m_run[1]) < 5e-4
                  and abs(float(pr['TOB_pct']) - m_run[2]) < 0.05 and int(pr['muestras']) == len(win))
            same = 'yes' if ok else 'NO (%s, %s, %s, %s samples)' % (pr['OS'], pr['US'], pr['TOB_pct'], pr['muestras'])
            tot['same_metrics'] += ok
        print('%-14s %8d  %15.5f  %7d  %20d   %.4f %.4f  %5.1f   %s' % (
            name, len(z), worst, len(win), diff, m_sim[0], m_sim[1], m_sim[2], same))
        tot['runs'] += 1; tot['readings'] += len(z); tot['window'] += len(win); tot['diff'] += diff
        tot['worst'] = max(tot['worst'], worst)
    print('In total: %d runs, %d readings, largest difference between the model and a published reading %.5f °C; '
          '%d samples in the windows, %d of them different in the simulated closed loop; metrics equal to those of the '
          'paper in %d runs.' % (tot['runs'], tot['readings'], tot['worst'], tot['window'], tot['diff'], tot['same_metrics']))
    return tot


# ---------------------------------------------------------------------------------------------------------------------
# Part 2: sensitivity
# ---------------------------------------------------------------------------------------------------------------------
def summary(p, D):
    vals, _ = simulate(p, D, WARMUP + HOUR)
    vals = vals[WARMUP:]
    ms = [fidelity(vals[a:a + WINDOW]) for a in range(0, len(vals) - WINDOW + 1)]
    cols = list(zip(*ms))
    return [(statistics.median(c), min(c), max(c)) for c in cols]


def rates(p):
    heat = p['q_reac'] - p['k_loss'] * ((T_MIN + T_MAX) / 2 - p['t_amb'])      # valve closed, at the centre of the band
    return heat, p['q_cool'] - heat                                            # valve open


def sensitivity(out_csv=None, delays=(1, 2, 5), change=0.20):
    cases = [('Values of the paper', dict(BASE))]
    for key, label in (('q_reac', 'Q_reac'), ('q_cool', 'Q_cool'), ('k_loss', 'k_loss')):
        for f, sign in ((1 - change, '-'), (1 + change, '+')):
            p = dict(BASE); p[key] = BASE[key] * f
            cases.append(('%s %s%d%%' % (label, sign, round(change * 100)), p))
    print()
    print('Part 2. One parameter at a time, for decisions that become effective after D seconds.')
    print('Median over all the windows of %d s of a simulated run of %d s (first %d s discarded); in brackets, the lowest and '
          'the highest window.' % (WINDOW, HOUR, WARMUP))
    rows = []
    for D in delays:
        print()
        print('D = %d s        Q_reac Q_cool  k_loss | heats  cools  | OS [°C]            US [°C]            TOB [%%]' % D)
        for label, p in cases:
            (o, u, t) = summary(p, D)
            h, c = rates(p)
            print('%-19s %.3f  %.3f  %.4f | %.3f  %.3f  | %.2f [%.2f-%.2f]   %.2f [%.2f-%.2f]   %4.1f [%4.1f-%4.1f]' % (
                label, p['q_reac'], p['q_cool'], p['k_loss'], h, c, o[0], o[1], o[2], u[0], u[1], u[2], t[0], t[1], t[2]))
            rows.append(dict(case=label, q_reac=p['q_reac'], q_cool=p['q_cool'], k_loss=p['k_loss'], heat_rate=round(h, 4),
                             cool_rate=round(c, 4), D=D, OS_med=round(o[0], 4), OS_min=round(o[1], 4), OS_max=round(o[2], 4),
                             US_med=round(u[0], 4), US_min=round(u[1], 4), US_max=round(u[2], 4),
                             TOB_med=round(t[0], 2), TOB_min=round(t[1], 2), TOB_max=round(t[2], 2)))
    print()
    print('Ranges of the medians over the seven cases (values of the paper and the six changes of %d%%):' % round(change * 100))
    for D in delays:
        R = [r for r in rows if r['D'] == D]
        b = R[0]
        print('D = %d s: OS %.2f to %.2f °C (paper values %.2f), US %.2f to %.2f °C (%.2f), TOB %.1f to %.1f %% (%.1f)' % (
            D, min(r['OS_med'] for r in R), max(r['OS_med'] for r in R), b['OS_med'],
            min(r['US_med'] for r in R), max(r['US_med'] for r in R), b['US_med'],
            min(r['TOB_med'] for r in R), max(r['TOB_med'] for r in R), b['TOB_med']))
    print()
    print('Summary. Effect of the parameters against effect of the delay (medians).')
    names = [r['case'] for r in rows if r['D'] == delays[0]]
    get = lambda case, D, k: next(r[k] for r in rows if r['case'] == case and r['D'] == D)
    for k, unit in (('OS_med', '°C'), ('US_med', '°C'), ('TOB_med', 'points')):
        by_param = {D: max(abs(get(c, D, k) - get(names[0], D, k)) for c in names[1:]) for D in delays}
        by_delay = [get(c, delays[-1], k) - get(c, delays[0], k) for c in names]
        print('%-7s largest change with one parameter at %d%%: %s | change from D = %d s to D = %d s: %.2f to %.2f %s '
              '(%.2f with the values of the paper)' % (
                  k.split('_')[0], round(change * 100), ', '.join('%.2f at D = %d s' % (by_param[D], D) for D in delays),
                  delays[0], delays[-1], min(by_delay), max(by_delay), unit, by_delay[0]))
    if out_csv:
        with open(out_csv, 'w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
        print()
        print('written', out_csv)
    return rows


if __name__ == '__main__':
    base = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] not in ('', '-') else None
    out = sys.argv[2] if len(sys.argv) > 2 else None
    if base:
        check_runs(base)
    else:
        print('Part 1 skipped (no data folder given).')
    sensitivity(out)
