#!/usr/bin/env python3
"""Event accounting of the scalability runs (Appendix A of the paper): where does each event generated in the
steady-state window end?

Every event carries the identifier of its source and a sequence number, and the logs of the sources, of the Fog node and
of the CEP print them, so each event can be followed one by one:
  source log   "Publishing data = {id, seq, tg, ...} | To topic C|Z"        -> published
  Fog log      "Received data: {id, seq, tg, ...} | From topic: C|Z"         -> delivered by the broker to the Fog node
  CEP log      "Received data: {id, seq, tg, ...} |From topic: C|Z"          -> received at the CEP ingress
  CEP log      "ESPER_DIAG | drop_reason=late_out_of_W|buffer_overflow ..."  -> rejected by the lateness window /
                                                                                evicted from the ingress buffer
An event published and never received at the CEP ingress was lost in MQTT. An event received at the ingress and neither
rejected nor evicted was released to the engine (processed). The broker log has one line per message received and per
message sent to each subscriber, without identifiers, so it is counted over the same interval with one-second resolution.

Window: the last 180 s of readings of the thermal sensor stored by the Fog node (topic Z), as in the other scripts.
Events are assigned to the window by their generation timestamp tg. Topic C carries the background sensors and topic Z
the thermal sensor.

The script needs the complete logs of a run (raw/logs/ with the logs of the sensors, the thermal sensor, the Fog node,
the CEP and the broker), which are not part of the light data of this repository (see data/README.md). Its result for
the 30 scalability runs of the paper is data/scalability/event_accounting_l180.csv.

Usage: python3 analysis/event_accounting.py <out_dir> <run_dir> [<run_dir> ...]   one JSON file per run in <out_dir>
       python3 analysis/event_accounting.py --csv <out.csv> <out_dir>            per-run table from those JSON files
"""
import csv, glob, json, os, re, sys, time

WIN = 180.0
RE_EV = re.compile(r'"id": "(\w+?)_(\d+)", "seq": (\d+), "tg": (\d+)')
RE_DIAG = re.compile(r'drop_reason=(\w+) \| topic=(\w+) \| id=(\w+?)_(\d+) \| tg=(\d+) \| seq=(\d+) \| now=(\d+)')
RE_MOSQ = re.compile(r"^(\d+): (Received PUBLISH from|Sending PUBLISH to) (\S+) \(d\d, q(\d), r\d, m\d+, '([^']+)'")
REASONS = ('late_out_of_W', 'buffer_overflow')
COLUMNS = ['run', 'nodes', 'published', 'delivered_to_fog', 'received_cep', 'lost_in_mqtt', 'rejected_late', 'evicted_overflow',
           'processed', 'pct_processed', 'thermal_published', 'thermal_received_cep', 'thermal_rejected_late',
           'thermal_evicted_overflow', 'thermal_processed', 'duplicates']


def num(v):
    """Mongo exports 64-bit integers as {high, low}."""
    if isinstance(v, dict):
        return v['high'] * 2 ** 32 + (v['low'] % 2 ** 32)
    return v


def load_json(p):
    t = open(p, encoding='utf-8').read()
    try:
        return json.loads(t)
    except Exception:
        return [json.loads(l) for l in t.splitlines() if l.strip()]


def one(pattern, what):
    g = sorted(glob.glob(pattern))
    if not g:
        sys.exit('missing %s (%s): the complete logs of the run are needed' % (what, pattern))
    return g[0]


def key(dev, seq):
    return dev * 1000000 + seq


def stats(xs):
    if not xs:
        return None
    xs = sorted(xs)
    return {'n': len(xs), 'min': xs[0], 'med': xs[len(xs) // 2], 'p95': xs[min(len(xs) - 1, int(0.95 * len(xs)))], 'max': xs[-1]}


def account(run):
    name = os.path.basename(run.rstrip('/'))
    logs = os.path.join(run, 'raw', 'logs')
    out = {'run': name, 'nodes': int(json.load(open(os.path.join(run, 'config.json')))['nodos'])}

    # ---- window ----
    Z = load_json(one(os.path.join(run, 'raw', 'mongo', '*__Z.json'), 'export of topic Z'))
    tz = sorted(num(z['tg']) for z in Z if 'tg' in z and 'val' in z and num(z['tg']) > 0)
    a, b = tz[-1] - int(WIN * 1000), tz[-1]
    out['window'] = {'t0': a, 't1': b}

    # ---- sources: background sensors (topic C) and thermal sensor (topic Z) ----
    pub = {'C': {}, 'Z': {}}; dup_pub = 0; src = {}
    for label, pattern, topic in (('sensors', 'fogfoga0-sensor-*.log', 'C'), ('thermal', 'closedloopsensor-*.log', 'Z')):
        p = one(os.path.join(logs, pattern), 'log of the ' + label); n = 0; first = last = None
        with open(p, encoding='utf-8', errors='replace') as f:
            for line in f:
                if 'Publishing data' in line:
                    m = RE_EV.search(line)
                    if m:
                        n += 1; tg = int(m.group(4))
                        if first is None: first = tg
                        last = tg
                        if a <= tg <= b:
                            k = key(int(m.group(2)), int(m.group(3)))
                            if k in pub[topic]: dup_pub += 1
                            pub[topic][k] = tg
        src[label] = {'lines_published': n, 'first_tg': first, 'last_tg': last}
    out['source_logs'] = src

    # ---- Fog node: what the broker delivered to a subscriber without CPU limit ----
    fog = {'C': set(), 'Z': set()}; fog_dup = 0; ffirst = flast = None; nfog = 0
    with open(one(os.path.join(logs, 'fogfoga0-fog-*.log'), 'log of the Fog node'), encoding='utf-8', errors='replace') as f:
        for line in f:
            if 'Received data' in line:
                m = RE_EV.search(line)
                if not m: continue
                nfog += 1; tg = int(m.group(4))
                if ffirst is None: ffirst = tg
                flast = tg
                if a <= tg <= b:
                    topic = 'Z' if m.group(1).startswith('Closed') else 'C'; k = key(int(m.group(2)), int(m.group(3)))
                    if k in fog[topic]: fog_dup += 1
                    fog[topic].add(k)
    out['fog_log'] = {'lines_received': nfog, 'first_tg': ffirst, 'last_tg': flast}

    # ---- CEP: received at the ingress, rejected by the window, evicted from the buffer ----
    rx = {'C': set(), 'Z': set()}; rx_dup = 0; drop = {r: {'C': {}, 'Z': {}} for r in REASONS}; other_reasons = {}
    first_rx = last_rx = None; nrx = 0
    with open(one(os.path.join(logs, 'fogfoga0-cep-esper-*.log'), 'log of the CEP'), encoding='utf-8', errors='replace') as f:
        for line in f:
            if line.startswith('ESPER_DIAG'):
                m = RE_DIAG.search(line)
                if not m: continue
                reason, topic, tg, now = m.group(1), m.group(2), int(m.group(5)), int(m.group(7))
                if a <= tg <= b:
                    if reason in drop:
                        drop[reason][topic][key(int(m.group(4)), int(m.group(6)))] = now - tg
                    else:
                        other_reasons[reason] = other_reasons.get(reason, 0) + 1
            elif 'Received data' in line:
                m = RE_EV.search(line)
                if not m: continue
                nrx += 1; tg = int(m.group(4))
                if first_rx is None: first_rx = tg
                last_rx = tg
                if a <= tg <= b:
                    topic = 'Z' if m.group(1).startswith('Closed') else 'C'; k = key(int(m.group(2)), int(m.group(3)))
                    if k in rx[topic]: rx_dup += 1
                    rx[topic].add(k)
    out['cep_log'] = {'lines_received': nrx, 'first_rx_tg': first_rx, 'last_rx_tg': last_rx, 'other_drop_reasons': other_reasons}
    out['duplicates'] = {'source_lines': dup_pub, 'fog_lines': fog_dup, 'cep_ingress_lines': rx_dup}

    # ---- accounting by identity of the events generated in the window ----
    acc = {}
    for topic in ('C', 'Z'):
        P = set(pub[topic])
        R = rx[topic] & P; F = fog[topic] & P
        late = set(drop['late_out_of_W'][topic]) & P; ovf = set(drop['buffer_overflow'][topic]) & P
        acc[topic] = {
            'published': len(P), 'delivered_to_fog': len(F), 'received_cep': len(R),
            'not_delivered_fog': len(P - F), 'not_received_cep': len(P - R), 'missing_at_both': len(P - R - F),
            'rejected_late': len(late), 'evicted_overflow': len(ovf), 'late_and_overflow': len(late & ovf),
            'dropped_but_not_received': len((late | ovf) - R), 'processed': len(R - late - ovf),
        }
    acc['C']['sensors'] = len({k // 1000000 for k in pub['C']})
    out['accounting'] = acc
    out['age_ms_when_dropped_C'] = {r: stats(list(drop[r]['C'].values())) for r in REASONS}
    # the logs must cover the window: the sources and the Fog node from before its start, the CEP with some margin
    out['coverage'] = {
        'sources': src['sensors']['first_tg'] is not None and src['sensors']['first_tg'] <= a and src['sensors']['last_tg'] >= b,
        'fog': ffirst is not None and ffirst <= a and flast >= b,
        'cep_log_starts_before': first_rx is not None and first_rx < a,
        'cep_log_margin_before_s': None if first_rx is None else round((a - first_rx) / 1000, 1),
        'cep_log_margin_after_s': None if last_rx is None else round((last_rx - b) / 1000, 1),
    }

    # ---- broker log: lines per type over the same interval (seconds) ----
    cnt = {}; bfirst = blast = None; s0, s1 = a // 1000, b // 1000
    with open(one(os.path.join(logs, 'fogfoga0-mosquitto-*.log'), 'log of the broker'), encoding='utf-8', errors='replace') as f:
        for line in f:
            m = RE_MOSQ.match(line)
            if m:
                ts = int(m.group(1))
                if bfirst is None: bfirst = ts
                blast = ts
                if s0 <= ts <= s1:
                    who = m.group(3)
                    who = ('sensors' if who.startswith('sensthread') else 'thermal' if who.startswith('ClosedLoop') else
                           'cep' if 'Esper' in who else 'fog' if who.startswith('fogfoga0-fog') else
                           'actuator' if who.startswith('yun') or 'acta' in who else who)
                    k = ('rx_from_' if m.group(2).startswith('Received') else 'tx_to_') + who + '_' + m.group(5) + '_q' + m.group(4)
                    cnt[k] = cnt.get(k, 0) + 1
    out['broker_log'] = {'first_ts': bfirst, 'last_ts': blast, 'covers_window': bfirst is not None and bfirst < s0 and blast > s1,
                         'in_window': cnt}
    return out


def row(r):
    c, z, d = r['accounting']['C'], r['accounting']['Z'], r['duplicates']
    return {'run': r['run'], 'nodes': r['nodes'], 'published': c['published'], 'delivered_to_fog': c['delivered_to_fog'],
            'received_cep': c['received_cep'], 'lost_in_mqtt': c['not_received_cep'], 'rejected_late': c['rejected_late'],
            'evicted_overflow': c['evicted_overflow'], 'processed': c['processed'],
            'pct_processed': round(100.0 * c['processed'] / c['published'], 2), 'thermal_published': z['published'],
            'thermal_received_cep': z['received_cep'], 'thermal_rejected_late': z['rejected_late'],
            'thermal_evicted_overflow': z['evicted_overflow'], 'thermal_processed': z['processed'],
            'duplicates': d['source_lines'] + d['fog_lines'] + d['cep_ingress_lines']}


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--csv':
        rows = [row(json.load(open(p, encoding='utf-8'))) for p in sorted(glob.glob(os.path.join(sys.argv[3], '*.json')))]
        rows.sort(key=lambda r: (r['nodes'], r['run']))
        with open(sys.argv[2], 'w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS); w.writeheader(); w.writerows(rows)
        print('written', sys.argv[2], 'with', len(rows), 'runs')
        sys.exit(0)
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    out_dir = sys.argv[1]; os.makedirs(out_dir, exist_ok=True)
    for run in sys.argv[2:]:
        name = os.path.basename(run.rstrip('/')); dst = os.path.join(out_dir, name + '.json')
        if os.path.isfile(dst):
            continue
        t = time.time(); r = account(run)
        json.dump(r, open(dst, 'w', encoding='utf-8'), indent=1)
        c, cov = r['accounting']['C'], r['coverage']
        print(f"{name}: published {c['published']} | fog {c['delivered_to_fog']} | cep rx {c['received_cep']} | "
              f"rejected {c['rejected_late']} | evicted {c['evicted_overflow']} | processed {c['processed']} | "
              f"lost in MQTT {c['not_received_cep']} | duplicates {r['duplicates']} | "
              f"logs cover the window {cov['sources'] and cov['fog'] and cov['cep_log_starts_before']} ({time.time() - t:.0f} s)", flush=True)
