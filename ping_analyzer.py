import ctypes
import os
import re
import sys
import tkinter as tk
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from tkinter import filedialog, messagebox
from tkinter import font as tkfont

# ---------------------------------------------------------------- CULORI / FONT
BG = '#89CFF0'            # baby blue
BUBBLE = '#C9E9F8'        # bula "transparenta" (alb peste baby blue)
BUBBLE_EDGE = '#FFFFFF'
FIELD = '#E8F6FD'
BTN = '#DDF1FB'
BTN_HOVER = '#FFFFFF'
TEXT = '#000000'
FONT_FILE = 'LuckiestGuy-Regular.ttf'


def load_font_file():
    """Incarca fontul Luckiest Guy din fisierul .ttf de langa aplicatie (Windows)."""
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(base, FONT_FILE)
    if os.name == 'nt' and os.path.exists(path):
        try:
            ctypes.windll.gdi32.AddFontResourceExW(path, 0x10, 0)  # FR_PRIVATE
            return True
        except Exception:
            return False
    return False


# ---------------------------------------------------------------- PARSARE
TS_RE = re.compile(r'^(\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}:\d{2})\s+(.*)$')
IP_RE = re.compile(r'\b(\d{1,3}(?:\.\d{1,3}){3})\b')
TIME_RE = re.compile(r'(?:time|timp)\s*([<=])\s*(\d+)\s*ms', re.I)
TIMEOUT_RE = re.compile(r'timed out|expir', re.I)
UNREACH_RE = re.compile(r'unreachable|inaccesibil|general failure|transmit failed|e[sș]ec', re.I)
KIND_NAME = {'timeout': 'Request timed out', 'unreachable': 'Unreachable'}


def read_text(path):
    """Citeste fisierul indiferent de encoding (PowerShell scrie des UTF-16)."""
    with open(path, 'rb') as f:
        data = f.read()
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16', errors='replace')
    if data.startswith(b'\xef\xbb\xbf'):
        return data.decode('utf-8-sig', errors='replace')
    if b'\x00' in data[:400]:
        return data.decode('utf-16-le', errors='replace')
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return data.decode('cp1252', errors='replace')


def parse_ts(s):
    try:
        return datetime.strptime(s, '%d.%m.%Y %H:%M:%S')
    except ValueError:
        return None


def parse_file(path):
    lines = read_text(path).splitlines()
    replies, events = [], []
    pinging_ip = None
    ip_votes = Counter()

    for raw in lines:
        raw = raw.strip()
        m = TS_RE.match(raw)
        if not m:
            continue
        ts = parse_ts(m.group(1))
        body = m.group(2)

        if pinging_ip is None and re.search(r'pinging|ping ', body, re.I):
            ipm = IP_RE.search(body)
            if ipm:
                pinging_ip = ipm.group(1)

        tm = TIME_RE.search(body)
        if tm:
            replies.append((ts, int(tm.group(2))))
            ipm = IP_RE.search(body)
            if ipm:
                ip_votes[ipm.group(1)] += 1
        elif UNREACH_RE.search(body):
            events.append((ts, 'unreachable'))
        elif TIMEOUT_RE.search(body):
            events.append((ts, 'timeout'))

    fm = IP_RE.search(os.path.basename(path))
    if fm:
        ip = fm.group(1)
    elif pinging_ip:
        ip = pinging_ip
    elif ip_votes:
        ip = ip_votes.most_common(1)[0][0]
    else:
        ip = 'necunoscut'
    return {'ip': ip, 'file': path, 'replies': replies, 'events': events}


def compute_outages(replies, events):
    seq = [(ts, 'ok') for ts, _ in replies] + list(events)
    seq.sort(key=lambda x: (x[0] is None, x[0] or datetime.min))
    outages, cur = [], None
    for ts, kind in seq:
        if kind == 'ok':
            if cur:
                outages.append(cur)
                cur = None
        else:
            if cur is None:
                cur = {'start': ts, 'end': ts, 'count': 0}
            cur['end'] = ts
            cur['count'] += 1
    if cur:
        outages.append(cur)
    return outages


# ---------------------------------------------------------------- FORMATARE
def fmt_dt(d):
    return d.strftime('%d.%m.%Y %H:%M:%S') if d else '?'


def fmt_dur(sec):
    sec = int(sec)
    h, r = divmod(sec, 3600)
    mi, s = divmod(r, 60)
    if h:
        return f'{h}h {mi}m {s}s'
    if mi:
        return f'{mi}m {s}s'
    return f'{s}s'


def group_label(ts, mode):
    if ts is None:
        return 'ora necunoscuta'
    if mode == 'hour':
        return f'{ts:%d.%m.%Y} {ts:%H}:00 - {ts:%H}:59'
    if mode == 'minute':
        return ts.strftime('%d.%m.%Y %H:%M')
    return ts.strftime('%d.%m.%Y %H:%M:%S')


def parse_range(s, end=False):
    s = s.strip()
    if not s:
        return None
    for f, date_only in (('%d.%m.%Y %H:%M:%S', False), ('%d.%m.%Y %H:%M', False), ('%d.%m.%Y', True)):
        try:
            d = datetime.strptime(s, f)
            if end and date_only:
                d = d + timedelta(days=1) - timedelta(seconds=1)
            elif end and f == '%d.%m.%Y %H:%M':
                d = d + timedelta(seconds=59)
            return d
        except ValueError:
            continue
    raise ValueError(f'Data invalida: {s}')


# ---------------------------------------------------------------- ANALIZA
def analyze_folder(folder, o):
    thr = o['threshold']
    files = []
    if o['recursive']:
        for root, _, names in os.walk(folder):
            files += [os.path.join(root, n) for n in names if n.lower().endswith('.txt')]
    else:
        files = [os.path.join(folder, n) for n in os.listdir(folder) if n.lower().endswith('.txt')]
    files.sort()

    def in_range(ts):
        if ts is None:
            return True
        if o['dt_from'] and ts < o['dt_from']:
            return False
        if o['dt_to'] and ts > o['dt_to']:
            return False
        return True

    by_ip, errors = defaultdict(list), []
    for p in files:
        try:
            r = parse_file(p)
        except Exception as e:
            errors.append((p, str(e)))
            continue
        if o['ip_filter'] and o['ip_filter'] not in r['ip']:
            continue
        r['replies'] = [x for x in r['replies'] if in_range(x[0])]
        r['events'] = [x for x in r['events'] if in_range(x[0])]
        r['outages'] = compute_outages(r['replies'], r['events'])
        by_ip[r['ip']].append(r)

    mode_name = {'hour': 'ORA', 'minute': 'MINUT', 'second': 'SECUNDA'}[o['group']]
    out = ['RAPORT ANALIZA PING', f'Folder: {folder}',
           f'Prag: peste {thr} ms  |  Fisiere .txt gasite: {len(files)}']
    if o['ip_filter']:
        out.append(f'Filtru IP: {o["ip_filter"]}')
    if o['dt_from'] or o['dt_to']:
        out.append(f'Interval: {fmt_dt(o["dt_from"]) if o["dt_from"] else "-"}  pana la  '
                   f'{fmt_dt(o["dt_to"]) if o["dt_to"] else "-"}')
    out.append(f'Generat: {datetime.now():%d.%m.%Y %H:%M:%S}')
    out.append('=' * 28)

    for ip in sorted(by_ip):
        parsed = by_ip[ip]
        replies = [r for p in parsed for r in p['replies']]
        events = [e for p in parsed for e in p['events']]
        outages = [x for p in parsed for x in p['outages']]
        timeouts = sum(1 for _, k in events if k == 'timeout')
        unreach = sum(1 for _, k in events if k == 'unreachable')
        total = len(replies) + len(events)
        over = [(ts, ms) for ts, ms in replies if ms > thr]
        times = [ms for _, ms in replies]
        all_ts = [t for t, _ in replies if t] + [t for t, _ in events if t]

        out += ['', f'IP: {ip}', '-' * 28]
        out.append(f'Fisiere analizate: {len(parsed)}')
        for p in parsed:
            out.append(os.path.basename(p['file']))
        if all_ts:
            out.append(f'Perioada: {fmt_dt(min(all_ts))}  -  {fmt_dt(max(all_ts))}')
        out.append(f'Total pachete: {total}')
        out.append(f'Raspunsuri OK: {len(replies)}')
        out.append(f'Timpul a depasit {thr} ms de: {len(over)} ori')
        out.append(f'Unreachable: {unreach} ori')
        out.append(f'Request timed out: {timeouts} ori')
        if total:
            lost = unreach + timeouts
            out.append(f'Pierderi: {lost} din {total} ({lost * 100 / total:.2f}%)')
        if times:
            out.append(f'Timp minim / mediu / maxim: {min(times)} / {sum(times) / len(times):.1f} / {max(times)} ms')
            buckets = [('<=1 ms', 0, 1), ('2-5 ms', 2, 5), ('6-10 ms', 6, 10),
                       ('11-50 ms', 11, 50), ('51-100 ms', 51, 100), ('>100 ms', 101, 10 ** 9)]
            out.append('Distributie timpi:  ' + '   |   '.join(
                f'{n}: {sum(1 for t in times if lo <= t <= hi)}' for n, lo, hi in buckets))

        # ---- pierderi grupate pe ora / minut / secunda
        out.append('')
        if events:
            groups = {}
            for ts, kind in events:
                key = group_label(ts, o['group'])
                if key not in groups:
                    groups[key] = [ts or datetime.min, Counter()]
                groups[key][1][kind] += 1
            out.append(f'PIERDERI PE {mode_name} ({len(groups)} intervale):')
            for key, (first, c) in sorted(groups.items(), key=lambda kv: kv[1][0]):
                n = sum(c.values())
                det = ', '.join(f'{v} {KIND_NAME[k]}' for k, v in c.items())
                out.append(f'{key}  =>  {n} {"pierdere" if n == 1 else "pierderi"} ({det})')
            if o['detail']:
                out += ['', 'FIECARE PIERDERE (ora exacta):']
                for ts, kind in sorted(events, key=lambda x: (x[0] is None, x[0] or datetime.min)):
                    out.append(f'{fmt_dt(ts)}  -  {KIND_NAME[kind]}')
        else:
            out.append('Nicio pierdere.')

        # ---- timpi peste prag
        if over:
            out.append('')
            if o['all_over']:
                out.append(f'TOTI TIMPII PESTE {thr} ms ({len(over)}):')
                for ts, ms in sorted(over, key=lambda x: (x[0] is None, x[0] or datetime.min)):
                    out.append(f'{fmt_dt(ts)}  =>  {ms} ms')
            else:
                out.append(f'CEI MAI MARI 10 TIMPI (peste {thr} ms):')
                for ts, ms in sorted(over, key=lambda x: -x[1])[:10]:
                    out.append(f'{fmt_dt(ts)}  =>  {ms} ms')

        # ---- perioade de cadere
        if outages:
            out += ['', f'PERIOADE DE CADERE ({len(outages)}):']
            for x in sorted(outages, key=lambda x: (x['start'] is None, x['start'] or datetime.min)):
                dur = fmt_dur((x['end'] - x['start']).total_seconds() + 1) if x['start'] and x['end'] else '?'
                out.append(f'{fmt_dt(x["start"])}  -  {fmt_dt(x["end"])}  =>  {x["count"]} pachete, ~{dur}')
        out.append('=' * 28)

    if not by_ip:
        out += ['', 'Nu am gasit date de ping (verifica folderul, filtrul IP sau intervalul).']
    for p, e in errors:
        out.append(f'EROARE la {p}: {e}')
    return '\n'.join(out)


# ---------------------------------------------------------------- WIDGET-URI BULE
def round_rect(c, x1, y1, x2, y2, r, **kw):
    r = max(2, min(r, (x2 - x1) // 2, (y2 - y1) // 2))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


class Bubble(tk.Canvas):
    """Bula 'transparenta' care contine alte widget-uri in .inner"""

    def __init__(self, parent, radius=28, pad=14, auto_height=True, **kw):
        super().__init__(parent, bg=BG, highlightthickness=0, bd=0, **kw)
        self.radius, self.pad, self.auto = radius, pad, auto_height
        self.inner = tk.Frame(self, bg=BUBBLE)
        self.win = self.create_window(pad, pad, window=self.inner, anchor='nw')
        self.bind('<Configure>', self._redraw)
        if auto_height:
            self.inner.bind('<Configure>', lambda e: self.config(height=e.height + 2 * self.pad))

    def _redraw(self, e):
        self.delete('bubble')
        round_rect(self, 2, 2, e.width - 2, e.height - 2, self.radius,
                   fill=BUBBLE, outline=BUBBLE_EDGE, width=2, tags='bubble')
        self.tag_lower('bubble')
        if self.auto:
            self.itemconfigure(self.win, width=e.width - 2 * self.pad)
        else:
            self.itemconfigure(self.win, width=e.width - 2 * self.pad, height=e.height - 2 * self.pad)


class BubbleButton(tk.Canvas):
    def __init__(self, parent, text, command, font, width=190, height=52, bg_outer=BUBBLE):
        super().__init__(parent, width=width, height=height, bg=bg_outer, highlightthickness=0, bd=0, cursor='hand2')
        self.command = command
        self.shape = round_rect(self, 2, 2, width - 2, height - 2, 26, fill=BTN, outline=BUBBLE_EDGE, width=2)
        self.create_text(width // 2, height // 2, text=text, font=font, fill=TEXT)
        self.bind('<Enter>', lambda e: self.itemconfigure(self.shape, fill=BTN_HOVER))
        self.bind('<Leave>', lambda e: self.itemconfigure(self.shape, fill=BTN))
        self.bind('<Button-1>', lambda e: self.command())


# ---------------------------------------------------------------- APLICATIA
class App(tk.Tk):
    def __init__(self, font_loaded):
        super().__init__()
        self.title('Ping Analyzer')
        self.geometry('860x680')
        self.minsize(760, 560)
        self.configure(bg=BG)

        fams = set(tkfont.families())
        self.ff = 'Luckiest Guy' if 'Luckiest Guy' in fams else 'Comic Sans MS'
        self.font_ok = self.ff == 'Luckiest Guy'
        self.f_ui = (self.ff, 13)
        self.f_small = (self.ff, 11)
        self.f_out = (self.ff, 13)
        self.f_head = (self.ff, 18)

        self.folder = tk.StringVar()
        self.threshold = tk.StringVar(value='1')
        self.ip_filter = tk.StringVar()
        self.dt_from = tk.StringVar()
        self.dt_to = tk.StringVar()
        self.group = tk.StringVar(value='hour')
        self.recursive = tk.BooleanVar(value=False)
        self.detail = tk.BooleanVar(value=False)
        self.all_over = tk.BooleanVar(value=False)

        self.build()

    # --- helpers de UI
    def lbl(self, parent, text, font=None):
        return tk.Label(parent, text=text, bg=BUBBLE, fg=TEXT, font=font or self.f_ui)

    def entry(self, parent, var, width):
        return tk.Entry(parent, textvariable=var, width=width, font=self.f_ui, bg=FIELD, fg=TEXT,
                        insertbackground=TEXT, relief='flat', justify='center',
                        highlightthickness=2, highlightbackground=BUBBLE_EDGE, highlightcolor=BUBBLE_EDGE)

    def check(self, parent, text, var):
        return tk.Checkbutton(parent, text=text, variable=var, bg=BUBBLE, fg=TEXT, font=self.f_small,
                              activebackground=BUBBLE, activeforeground=TEXT, selectcolor=FIELD,
                              highlightthickness=0, bd=0)

    def radio(self, parent, text, value):
        return tk.Radiobutton(parent, text=text, variable=self.group, value=value, bg=BUBBLE, fg=TEXT,
                              font=self.f_small, activebackground=BUBBLE, activeforeground=TEXT,
                              selectcolor=FIELD, highlightthickness=0, bd=0)

    def row(self, parent):
        f = tk.Frame(parent, bg=BUBBLE)
        f.pack(pady=5)
        return f

    def build(self):
        opts = Bubble(self)
        opts.pack(fill='x', padx=16, pady=(14, 8))
        box = opts.inner

        r = self.row(box)
        self.lbl(r, 'Folder:').pack(side='left', padx=6)
        self.entry(r, self.folder, 28).pack(side='left', padx=6, ipady=4)
        BubbleButton(r, 'Alege folder', self.pick, self.f_ui, width=190).pack(side='left', padx=6)

        r = self.row(box)
        self.lbl(r, 'Prag (ms):').pack(side='left', padx=4)
        self.entry(r, self.threshold, 5).pack(side='left', padx=4, ipady=4)
        self.lbl(r, 'Doar IP:').pack(side='left', padx=(16, 4))
        self.entry(r, self.ip_filter, 15).pack(side='left', padx=4, ipady=4)

        r = self.row(box)
        self.lbl(r, 'De la:').pack(side='left', padx=4)
        self.entry(r, self.dt_from, 16).pack(side='left', padx=4, ipady=4)
        self.lbl(r, 'Pana la:').pack(side='left', padx=(16, 4))
        self.entry(r, self.dt_to, 16).pack(side='left', padx=4, ipady=4)

        self.lbl(box, 'Data: zz.ll.aaaa  sau  zz.ll.aaaa hh:mm   |   gol = tot', self.f_small).pack()

        r = self.row(box)
        self.lbl(r, 'Grupeaza pierderile pe:', self.f_small).pack(side='left', padx=6)
        self.radio(r, 'Ora', 'hour').pack(side='left', padx=6)
        self.radio(r, 'Minut', 'minute').pack(side='left', padx=6)
        self.radio(r, 'Secunda', 'second').pack(side='left', padx=6)

        r = self.row(box)
        self.check(r, 'Include subfoldere', self.recursive).pack(side='left', padx=8)
        self.check(r, 'Fiecare pierdere cu ora exacta', self.detail).pack(side='left', padx=8)
        self.check(r, 'Toti timpii peste prag', self.all_over).pack(side='left', padx=8)

        r = self.row(box)
        BubbleButton(r, 'Analizeaza', self.run, self.f_ui, width=200).pack(side='left', padx=10)
        BubbleButton(r, 'Salveaza raport', self.save, self.f_ui, width=230).pack(side='left', padx=10)

        res = Bubble(self, auto_height=False)
        res.pack(fill='both', expand=True, padx=16, pady=(8, 16))
        sb = tk.Scrollbar(res.inner)
        sb.pack(side='right', fill='y')
        self.text = tk.Text(res.inner, font=self.f_out, bg=BUBBLE, fg=TEXT, relief='flat', wrap='word',
                            highlightthickness=0, bd=0, yscrollcommand=sb.set, spacing1=2, spacing3=2)
        self.text.pack(side='left', fill='both', expand=True)
        sb.config(command=self.text.yview)
        self.text.tag_configure('c', justify='center')
        self.text.tag_configure('h', justify='center', font=self.f_head)

    # --- actiuni
    def show(self, report):
        self.text.config(state='normal')
        self.text.delete('1.0', 'end')
        for line in report.split('\n'):
            tag = 'h' if line.startswith(('IP:', 'RAPORT')) else 'c'
            self.text.insert('end', line + '\n', tag)

    def pick(self):
        d = filedialog.askdirectory(title='Alege folderul cu log-uri')
        if d:
            self.folder.set(d)

    def run(self):
        folder = self.folder.get().strip()
        if not folder or not os.path.isdir(folder):
            messagebox.showwarning('Atentie', 'Alege un folder valid.')
            return
        try:
            opts = {
                'threshold': int(self.threshold.get()),
                'recursive': self.recursive.get(),
                'ip_filter': self.ip_filter.get().strip(),
                'dt_from': parse_range(self.dt_from.get()),
                'dt_to': parse_range(self.dt_to.get(), end=True),
                'group': self.group.get(),
                'detail': self.detail.get(),
                'all_over': self.all_over.get(),
            }
        except ValueError as e:
            messagebox.showwarning('Atentie', str(e) if 'Data' in str(e) else 'Pragul trebuie sa fie un numar intreg.')
            return
        self.config(cursor='watch')
        self.update()
        try:
            self.show(analyze_folder(folder, opts))
        except Exception as e:
            messagebox.showerror('Eroare', str(e))
        finally:
            self.config(cursor='')

    def save(self):
        text = self.text.get('1.0', 'end').strip()
        if not text:
            messagebox.showinfo('Info', 'Nu exista raport. Apasa mai intai Analizeaza.')
            return
        p = filedialog.asksaveasfilename(defaultextension='.txt', initialfile='raport_ping.txt',
                                         filetypes=[('Text', '*.txt')])
        if p:
            with open(p, 'w', encoding='utf-8') as f:
                f.write(text)


if __name__ == '__main__':
    loaded = load_font_file()
    App(loaded).mainloop()