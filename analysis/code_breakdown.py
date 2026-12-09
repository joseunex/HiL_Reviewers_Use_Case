#!/usr/bin/env python3
"""Generated and hand-written code of the batch reactor use case, counted on the files of this repository.
It prints the breakdown behind the shares of generated code that the paper reports (Section 8) and, with --markdown,
writes CODE_BREAKDOWN.md.

Counting rules
  - Unit: non-blank lines of each file.
  - What is counted: the files that are deployed and executed as part of the system in each configuration.
      containerized  every component runs as a container in the cluster
      HiL bench      the thermal sensor runs on the Raspberry Pi and the Arduino Yún is the actuator, so the generated
                     actuator and its manifest are not deployed
  - Generated: produced by the M2TT from the model. Hand-written: everything else that belongs to the system.
  - Not counted: generated files that are not deployed in these experiments, and the scripts written to run and
    analyze the experiments and to set up the bench, which are not part of the simulated system. They are listed
    with their size so that nothing in the repository is left out.
  - apply-all.sh is generated with 34 lines. The repository version has options added by hand to run the experiments
    (CPU limit of the CEP, number of nodes, variants of the bench). Its 34 generated lines are counted as generated
    and the rest goes with the experiment scripts.

Usage: python3 analysis/code_breakdown.py [<repository root>] [--csv <out.csv>] [--markdown <CODE_BREAKDOWN.md>]
"""
import argparse, csv, os

APPLY_ALL_GENERATED = 34      # non-blank lines of apply-all.sh as the M2TT generate it
K8S = 'DeployV2/k8s/'
ARDUINO_VARIANT = ['sensthread1/sensthread1.ino', 'sensthread1/load-config-arduino-sensthread1.py']
YUN_ACTUATOR = ['hil_bench/yun_actuator/yun_actuator.ino', 'hil_bench/yun_actuator/hil_clock.py']
CAMPAIGN = 'hil_bench/campaign/run_campaign.sh'
SOURCE_FOLDERS = ('ClosedLoopSensor', 'DeployV2', 'EsperComponentfoga0', 'Testing', 'acta0', 'analysis', 'foga0', 'hil_bench',
                  'sensthread1')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('root', nargs='?', default='.')
    ap.add_argument('--csv', default=None)
    ap.add_argument('--markdown', default=None)
    a = ap.parse_args()
    root = a.root

    def lines(path):
        b = open(os.path.join(root, path), 'rb').read()
        try:
            s = b.decode('utf-8')
        except UnicodeDecodeError:
            s = b.decode('latin-1')
        return sum(1 for l in s.split('\n') if l.strip())

    def tree(folder, exclude=()):
        res = []
        for dp, dn, fn in os.walk(os.path.join(root, folder)):
            dn[:] = sorted(d for d in dn if d not in ('.git', 'target', 'node_modules', '__pycache__'))
            for x in sorted(fn):
                rel = os.path.relpath(os.path.join(dp, x), root).replace(os.sep, '/')
                if rel not in exclude:
                    res.append(rel)
        return res

    # (label, origin, files, counted in the containerized configuration, counted in the HiL bench)
    groups = [
        ('Background sensors (sensthread1/)', 'generated', tree('sensthread1', ARDUINO_VARIANT), True, True),
        ('Fog node (foga0/)', 'generated', tree('foga0'), True, True),
        ('CEP engine (EsperComponentfoga0/)', 'generated', tree('EsperComponentfoga0'), True, True),
        ('Actuator (acta0/)', 'generated', tree('acta0'), True, False),
        ('Kubernetes manifest of the actuator', 'generated', [K8S + 'fogfoga0-actuator-acta0.manifest.yaml'], True, False),
        ('Other Kubernetes manifests and deployment scripts (DeployV2/k8s/)', 'generated',
         [K8S + f for f in ('fogfoga0-cep-esper.manifest.yaml', 'fogfoga0-fog.manifest.yaml', 'fogfoga0-mongo.manifest.yaml',
                            'fogfoga0-mosquitto.manifest.yaml', 'fogfoga0-mosquitto.nodeport.yaml',
                            'fogfoga0-sensor-sensthread1.manifest.yaml', 'reset-all.sh', 'apply-all.sh')], True, True),
        ('Packaging scripts (Testing/Packaging/)', 'generated', [f for f in tree('Testing/Packaging') if lines(f) > 0], True, True),
        ('Thermal sensor (ClosedLoopSensor/)', 'hand-written', tree('ClosedLoopSensor'), True, True),
        ('Kubernetes manifest of the thermal sensor, container', 'hand-written', [K8S + 'closedloopsensor.manifest.yaml'], True, False),
        ('Kubernetes manifest of the thermal sensor, Raspberry Pi', 'hand-written', [K8S + 'closedloopsensor.raspberry.manifest.yaml'], False, True),
        ('Actuator of the Arduino Yún (hil_bench/yun_actuator/)', 'hand-written', YUN_ACTUATOR, False, True),
    ]
    not_counted = [
        ('Generated, not deployed in these experiments (Arduino variant of the background sensor)', ARDUINO_VARIANT),
        ('Scripts that run and analyze the experiments (hand-written)',
         [K8S + 'run_experiment.py', K8S + 'analyze_experiment.py'] + tree('analysis') + [CAMPAIGN]),
        ('Scripts that set up the bench (hand-written)',
         [f for f in tree('hil_bench') if f not in YUN_ACTUATOR + [CAMPAIGN, 'hil_bench/README.md']]),
    ]

    def size(files):
        return sum(APPLY_ALL_GENERATED if f == K8S + 'apply-all.sh' else lines(f) for f in files)

    rows = []
    tot = {('generated', 'c'): 0, ('generated', 'h'): 0, ('hand-written', 'c'): 0, ('hand-written', 'h'): 0}
    print('%-68s %-12s %5s %6s   %-13s %s' % ('group', 'origin', 'files', 'lines', 'containerized', 'HiL bench'))
    for label, origin, files, c, h in groups:
        n = size(files)
        rows.append(dict(group=label, origin=origin, files=len(files), lines=n, containerized=n if c else 0, hil_bench=n if h else 0))
        tot[(origin, 'c')] += n if c else 0
        tot[(origin, 'h')] += n if h else 0
        print('%-68s %-12s %5d %6d   %-13s %s' % (label, origin, len(files), n, n if c else '-', n if h else '-'))
    print()
    for cfg, name in (('c', 'containerized'), ('h', 'HiL bench')):
        g, m = tot[('generated', cfg)], tot[('hand-written', cfg)]
        print('%-14s generated %5d   hand-written %4d   total %5d   generated share %.1f %%' % (name, g, m, g + m, 100.0 * g / (g + m)))
    apply_extra = lines(K8S + 'apply-all.sh') - APPLY_ALL_GENERATED
    print()
    print('Not counted:')
    for label, files in not_counted:
        n = sum(lines(f) for f in files)
        if label.startswith('Scripts that run'):
            n += apply_extra
            label += ', with the %d lines of options added to apply-all.sh' % apply_extra
        rows.append(dict(group=label, origin='not counted', files=len(files), lines=n, containerized=0, hil_bench=0))
        print('  %-112s files %2d  lines %5d' % (label, len(files), n))
    setup = next(r['lines'] for r in rows if r['group'].startswith('Scripts that set up the bench'))
    g, m = tot[('generated', 'h')], tot[('hand-written', 'h')]
    share_with_setup = 100.0 * g / (g + m + setup)
    print('  If the scripts that set up the bench were counted as hand-written, the share in the HiL bench would be %.1f %%.' % share_with_setup)
    # every source file of the repository is in one of the groups (documents and data aside)
    seen = set(f for _, _, fs, _, _ in groups for f in fs) | set(f for _, fs in not_counted for f in fs)
    rest = [f for d in SOURCE_FOLDERS for f in tree(d) if f not in seen and lines(f) > 0 and not f.lower().endswith('.md')]
    print()
    print('Files of the repository outside every group:', rest if rest else 'none (documents and data aside)')

    if a.csv:
        with open(a.csv, 'w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
        print('written', a.csv)
    if a.markdown:
        open(a.markdown, 'w', encoding='utf-8').write(markdown(rows, share_with_setup))
        print('written', a.markdown)


def markdown(rows, share_with_setup):
    gen = [r for r in rows if r['origin'] == 'generated']
    man = [r for r in rows if r['origin'] == 'hand-written']
    nc = [r for r in rows if r['origin'] == 'not counted']
    f0 = lambda n: f'{n:,}'
    cell = lambda n: f0(n) if n else '–'
    tot = lambda rs, k: sum(r[k] for r in rs)
    gc, gh, mc, mh = tot(gen, 'containerized'), tot(gen, 'hil_bench'), tot(man, 'containerized'), tot(man, 'hil_bench')
    share = lambda g, m: 100.0 * g / (g + m)

    def line(*c):
        return '| ' + ' | '.join(c) + ' |'

    t = [line('Group of files', 'Files', 'Lines', 'Containerized', 'HiL bench'), '|---|---:|---:|---:|---:|',
         line('**Generated by the M2TT from the model**', '', '', '', '')]
    t += [line(r['group'], str(r['files']), f0(r['lines']), cell(r['containerized']), cell(r['hil_bench'])) for r in gen]
    t += [line('*Generated, total*', str(tot(gen, 'files')), f0(tot(gen, 'lines')), f0(gc), f0(gh)),
          line('**Written by hand**', '', '', '', '')]
    t += [line(r['group'], str(r['files']), f0(r['lines']), cell(r['containerized']), cell(r['hil_bench'])) for r in man]
    t += [line('*Written by hand, total*', str(tot(man, 'files')), f0(tot(man, 'lines')), f0(mc), f0(mh)),
          line('**Total executed**', '', '', '**%s**' % f0(gc + mc), '**%s**' % f0(gh + mh)),
          line('**Share generated**', '', '', '**%.1f%%**' % share(gc, mc), '**%.1f%%**' % share(gh, mh))]
    n = [line('Group of files', 'Files', 'Lines'), '|---|---:|---:|'] + [line(r['group'], str(r['files']), f0(r['lines'])) for r in nc]
    return '''# Generated and hand-written code

This document gives the complete breakdown behind the shares of generated code that the paper reports for the batch
reactor use case (Section 8), %.0f%% in the containerized configuration and %.0f%% in the HiL bench. It is written by
`python3 analysis/code_breakdown.py . --markdown CODE_BREAKDOWN.md` from the root of the repository.

## Counting rules

- The unit is the non-blank line.
- We count the files of this repository that are deployed and executed as part of the system in each configuration.
  - **Containerized.** Every component runs as a container in the cluster.
  - **HiL bench.** The thermal sensor runs on the Raspberry Pi and the Arduino Yún is the actuator, so the generated
    actuator and its manifest are not deployed.
- A file is generated when the M2TT produce it from the model, and written by hand otherwise.
- Not counted: the generated files that are not deployed in these experiments, and the scripts written to run and
  analyze the experiments and to set up the bench, which are not part of the simulated system. They are listed below
  with their size.
- `DeployV2/k8s/apply-all.sh` is generated with 34 lines, which are counted as generated. The options added to it by
  hand to run the experiments are counted with the experiment scripts.

## Breakdown

Lines executed in each configuration.

''' % (share(gc, mc), share(gh, mh)) + '\n'.join(t) + '''

## Not counted

''' + '\n'.join(n) + '''

If the scripts that set up the bench were counted as written by hand, the share of generated code in the HiL bench
would be %.0f%%.
''' % share_with_setup


if __name__ == '__main__':
    main()
