"""Compare the xsim replay (out.txt from tb_disp.sv) with the Lean model's
expectations (expected.txt from `lake exe latesearch vectors`).

Per run: the list of pops of the run's port (cycle, time_abs) must be equal,
and the late flag of that port's type at the end must be equal (and, when
set, the first-late record must name that type and port 0).

usage: python3 compare.py expected.txt out.txt
"""
import sys


def parse(path, model):
    runs, cur = {}, None
    for line in open(path):
        f = line.split()
        if not f:
            continue
        if f[0] == 'RUN':
            cur = int(f[1])
            runs[cur] = {'cls': int(f[2]) if model else None, 'pops': [], 'end': None}
        elif f[0] == 'P':
            runs[cur]['pops'].append((int(f[1]), int(f[2]), int(f[3])))
        elif f[0] == 'END':
            runs[cur]['end'] = f[1:]
    return runs


def main():
    exp, out = parse(sys.argv[1], True), parse(sys.argv[2], False)
    agree = mism = 0
    late_runs = ontime_runs = 0
    for k, e in sorted(exp.items()):
        o = out.get(k)
        cls = e['cls']
        problems = []
        if o is None:
            problems.append('missing in xsim output')
        else:
            opops = [p for p in o['pops'] if p[1] == cls]
            if opops != e['pops']:
                problems.append('pops model %s xsim %s' % (e['pops'], opops))
            flags, first = o['end']
            xs_late = flags[2 - cls] == '1'          # flags printed {wave,data,trig}
            m_late = e['end'][0] == '1'
            if xs_late != m_late:
                problems.append('late flag model %d xsim %d' % (m_late, xs_late))
            if xs_late:
                want = '1' + format(cls, '02b') + '00000'
                if first != want:
                    problems.append('first-late %s, expected %s' % (first, want))
            if m_late:
                late_runs += 1
            else:
                ontime_runs += 1
        if problems:
            mism += 1
            print('run %d (class %d): %s' % (k, cls, '; '.join(problems)))
        else:
            agree += 1
    print('%d runs agree, %d differ (%d with a late dispatch, %d all on time)'
          % (agree, mism, late_runs, ontime_runs))
    return 1 if mism else 0


if __name__ == '__main__':
    sys.exit(main())
