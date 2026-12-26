"""Single-window Xiangqi table and Vietnamese conversation."""

import math
import tkinter as tk
from time import monotonic

from hri_live_voice.player import LEVELS
from hri_ur3e_sim.layout import FILES, GLYPHS, NAMES, TILES

from .game import squares

JADE, SEA, DARK = '#125c51', '#237665', '#103d37'
INK, MUTED, PAPER = '#19332f', '#59726c', '#fffefa'
GOLD, CREAM, RED = '#ffd58a', '#fff1ce', '#ae2624'
LIGHT, LINE = '#edf4f0', '#dee7e2'
FONT = 'Noto Sans'
HAN = 'Noto Serif CJK SC'


def rounded(c, x, y, X, Y, r, fill):
    return c.create_polygon(
        x + r,
        y,
        X - r,
        y,
        X,
        y,
        X,
        y + r,
        X,
        Y - r,
        X,
        Y,
        X - r,
        Y,
        x + r,
        Y,
        x,
        Y,
        x,
        Y - r,
        x,
        y + r,
        x,
        y,
        smooth=True,
        splinesteps=20,
        fill=fill,
        outline='',
    )


class View:
    def __init__(self, match):
        self.m = match
        self.window = w = tk.Tk()
        self.closed = False
        w.title('Mây   ·   Cờ tướng' + ('   ·   UR3e' if match.arm else ''))
        w.geometry(f'1070x{min(780, w.winfo_screenheight() - 75)}')
        w.minsize(876, 610)
        w.protocol('WM_DELETE_WINDOW', self.quit)
        w.configure(bg=PAPER)
        w.columnconfigure(0, weight=3, uniform='split')
        w.columnconfigure(1, weight=2, uniform='split')
        w.rowconfigure(0, weight=1)
        self.table = tk.Canvas(w, bg=DARK, highlightthickness=0, bd=0, width=1, height=1)
        self.table.grid(row=0, column=0, sticky='nsew')
        self.table.bind('<Button-1>', self.click)
        self.table.bind('<Motion>', self.hover)
        self.table.bind('<Leave>', lambda _: self.hover(None))
        self.right = r = tk.Frame(w, bg=PAPER, padx=22, pady=19)
        r.grid(row=0, column=1, sticky='nsew')
        top = tk.Frame(r, bg=PAPER)
        top.pack(fill='x', pady=(0, 14))
        icon = tk.Canvas(top, width=48, height=48, bg=PAPER, highlightthickness=0)
        icon.pack(side='left', padx=(0, 11))
        icon.create_oval(1, 1, 47, 47, fill=JADE, outline='')
        for x, y, a in [(16, 26, 7), (23, 22, 9), (32, 26, 7)]:
            icon.create_oval(x - a, y - a, x + a, y + a, outline='', fill=CREAM)
        icon.create_rectangle(16, 25, 32, 33, fill=CREAM, outline='')
        for x in (20, 28):
            icon.create_oval(x - 1, 24, x + 1, 27, fill=JADE, outline='')
        self.more = tk.Button(
            top,
            text='•••',
            command=self.menu,
            bd=0,
            relief='flat',
            padx=10,
            pady=7,
            highlightthickness=0,
            font=(FONT, 10, 'bold'),
            cursor='hand2',
            fg=JADE,
            bg=LIGHT,
            activebackground='#c4e4d8',
            activeforeground=INK,
        )
        self.more.pack(side='right')
        tk.Label(top, text='Mây', anchor='w', bg=PAPER, fg=INK, font=(FONT, 15, 'bold')).pack(fill='x')
        self.live_label = tk.Label(top, bg=PAPER, fg=SEA, anchor='w', font=(FONT, 10))
        self.live_label.pack(fill='x')
        tk.Frame(r, bg=LINE, height=1).pack(fill='x')
        self.chat = tk.Canvas(r, width=1, height=1, bg=PAPER, highlightthickness=0)
        self.chat.pack(fill='both', expand=True)
        for key, step in [('<Button-4>', -1), ('<Button-5>', 1)]:
            self.chat.bind(key, lambda e, d=step: self.chat.yview_scroll(d, 'units'))
        self.chat.configure(yscrollincrement=40)
        quick = tk.Frame(r, bg=PAPER)
        quick.pack(fill='x', pady=(8, 0))
        for label, cmd in (
            ('Gợi ý', 'Gợi ý'),
            ('Đố mình', 'Đố mình'),
            ('Hoàn tác', 'Hoàn tác'),
            ('Ván mới', 'Ván mới'),
        ):
            tk.Button(
                quick,
                text=label,
                command=lambda text=cmd: self.quick_command(text),
                bd=0,
                relief='flat',
                padx=9,
                pady=4,
                highlightthickness=0,
                font=(FONT, 9, 'bold'),
                cursor='hand2',
                fg=JADE,
                bg=LIGHT,
                activebackground='#c4e4d8',
                activeforeground=INK,
            ).pack(side='left', padx=(0, 6))
        box = tk.Frame(r, bg=LIGHT, padx=12, pady=13)
        box.pack(fill='x', pady=(8, 0))
        tk.Label(box, text='Enter ↵', fg=SEA, bg=LIGHT, font=(FONT, 9)).pack(side='right', padx=(7, 0))
        self.draft = tk.StringVar(master=w)
        self.entry = tk.Entry(
            box,
            bg=LIGHT,
            fg=INK,
            textvariable=self.draft,
            insertbackground=JADE,
            font=(FONT, 11),
            relief='flat',
            highlightthickness=0,
            width=8,
        )
        self.entry.pack(side='left', fill='x', expand=True)
        self.entry.bind('<Return>', lambda _: self.send())
        self.entry.bind('<Control-Return>', lambda _: self.send(chat=True))
        self.entry.bind('<KP_Enter>', lambda _: self.send())
        self.entry.bind('<Control-KP_Enter>', lambda _: self.send(chat=True))
        self.entry.bind('<Key>', lambda _: self.m.touch_activity())
        self.tip = tk.Label(
            self.entry, fg=MUTED, bg=LIGHT, font=(FONT, 10), anchor='w', cursor='xterm', bd=0
        )
        self.tip.bind('<Button-1>', lambda _: self.entry.focus_set())
        self.draft.trace_add('write', self.placeholder)
        self.placeholder()
        self.entry.focus_set()
        self.selected = self.over = None
        self.flipped = False
        self.drawn = self.lines = self.version = None
        self.last_msg_count = 0
        self.refresh = 0
        self.coords = {}
        w.bind('<Escape>', self.escape)

    def quick_command(self, text):
        self.m.hear(text)
        self.entry.focus_set()

    def flip_board(self):
        self.flipped = not self.flipped
        self.drawn = None
        self.draw()

    def escape(self, _):
        if self.m.quiz:
            self.m.hear('Thôi đố')
        elif self.m.offered_moves():
            self.m.hear('Hủy')
        else:
            self.select(None)
        self.entry.focus_set()

    def placeholder(self, *_):
        if self.draft.get():
            self.tip.place_forget()
        else:
            self.tip.place(x=4, y=0, relwidth=1, width=-4, relheight=1)

    def prompt(self):
        m = self.m
        if m.can_recover:
            return 'Kiểm tra bàn rồi nhập “Thử lại”…'
        if m.quiz:
            return 'Ô đích, “Gợi ý” hoặc “Thôi đố”…'
        if m.offered_moves():
            return 'Chọn quân hoặc nói “Hủy”…'
        if m.game.result:
            return '“Tổng kết ván” hoặc “Ván mới”…'
        if m.failed and m.ready and not m.game.red:
            return 'Nhập “Thử lại” để Mây đi tiếp…'
        return 'Nhắn Mây hoặc nhập nước đi…'

    def send(self, chat=False):
        text = self.draft.get().strip()
        if text:
            self.draft.set('')
            self.m.hear(text, chat=chat)
        return 'break'

    def menu(self):
        m, live = self.m, self.m.live
        if hasattr(self, 'settings'):
            self.settings.destroy()
        style = {
            'tearoff': 0,
            'bg': PAPER,
            'fg': INK,
            'font': (FONT, 10),
            'activebackground': LIGHT,
            'activeforeground': JADE,
        }
        self.settings = menu = tk.Menu(self.window, **style)
        if not m.offline:
            menu.add_command(
                label='Dừng Live' if live.process else 'Kết nối Live',
                command=live.stop if live.process else live.start,
            )
            if live.audio:
                menu.add_command(
                    label='Tắt loa' if live.sound else 'Bật loa',
                    command=lambda: m.set_sound(not live.sound),
                )
            menu.add_separator()
        menu.add_command(
            label=('Tắt' if live.commentary else 'Bật') + ' bình luận',
            command=lambda: setattr(live, 'commentary', not live.commentary),
        )
        menu.add_command(
            label='Lật hướng bàn cờ',
            command=self.flip_board,
        )
        menu.add_separator()
        menu.add_command(
            label='Tiếp tục ván cờ' if m.paused else 'Tạm dừng (chờ mình chút)',
            command=lambda: self.quick_command('Tiếp tục' if m.paused else 'Tạm dừng'),
        )
        menu.add_command(label='Gợi ý nước đi', command=lambda: self.quick_command('Gợi ý'))
        menu.add_command(
            label='Thôi đố' if m.quiz else 'Đố mình một câu',
            command=lambda: self.quick_command('Thôi đố' if m.quiz else 'Đố mình'),
        )
        menu.add_command(label='Hoàn tác lượt vừa rồi', command=lambda: self.quick_command('Hoàn tác'))
        if m.can_recover or (m.failed and m.ready and not m.game.red):
            menu.add_command(label='Thử lại', command=lambda: self.quick_command('Thử lại'))
        menu.add_command(label='Tổng kết ván', command=lambda: self.quick_command('Tổng kết ván'))
        menu.add_command(
            label='Ván mới' if m.game.result else 'Đầu hàng ván này',
            command=lambda: self.quick_command('Ván mới' if m.game.result else 'Đầu hàng'),
        )
        menu.add_separator()
        levels = tk.Menu(menu, **style)
        for key, name in LEVELS.items():
            levels.add_command(
                label=('✓  ' if key == m.override else '     ') + name,
                command=lambda k=key: m.set_level(k),
            )
        menu.add_cascade(label='Nhịp chơi', menu=levels)
        if m.arm:
            speeds = tk.Menu(menu, **style)
            for v in (0.75, 1.0, 1.25, 1.5):
                speeds.add_command(
                    label=('✓  ' if v == m.arm.speed else '     ') + f'{v:g}×',
                    command=lambda v=v: setattr(m.arm, 'speed', v),
                )
            menu.add_cascade(label='Tốc độ mô phỏng', menu=speeds)
        menu.tk_popup(self.more.winfo_rootx() - 130, self.more.winfo_rooty() + 38)

    def target(self, event):
        if not event or not self.coords:
            return None
        return next(
            (k for k, xy in self.coords.items() if math.dist(xy, (event.x, event.y)) < self.step * 0.47),
            None,
        )

    def hover(self, event):
        target = self.target(event)
        if target != self.over:
            self.over = target
            self.table.configure(cursor='hand2' if self.over else '')
            self.draw_hover()

    def draw_hover(self):
        c = self.table
        c.delete('hover_ring')
        if (
            not self.over
            or self.over == self.selected
            or self.over not in self.coords
            or not self.m.game.board.get(self.over, '').isupper()
        ):
            return
        x, y = self.coords[self.over]
        r = self.step * 0.407 + 4
        c.create_oval(x - r, y - r, x + r, y + r, fill='', outline=JADE, width=2.5, tags='hover_ring')

    def select(self, cell):
        self.selected = cell
        self.m.feedback = ''

    def click(self, event):
        m = self.m
        m.touch_activity()
        self.entry.focus_set()
        if not m.ready or not m.game.red:
            return
        cell = self.target(event)
        if m.quiz:
            if cell and cell != m.quiz.source:
                m.hear(cell)
        elif cell and any(cell in squares(move) for move in m.offered_moves()):
            m.hear(cell)
            self.selected = None
        elif not cell or cell == self.selected:
            self.select(None)
        elif m.game.board.get(cell, '').isupper():
            self.select(cell)
        elif self.selected:
            m.play(self.selected + cell)
            if not m.feedback:
                self.selected = None

    def draw(self):
        c, m = self.table, self.m
        g = m.game
        width, height = c.winfo_width(), c.winfo_height()
        phase = m.arm.stage if m.pending and m.arm else ''
        offered = tuple(squares(move)[0] for move in m.offered_moves())
        key = (
            width,
            height,
            self.flipped,
            m.command_version(),
            m.status,
            phase,
            self.selected,
            tuple(m.positions.values()),
            m.hint,
            offered,
            len(m.plan),
        )
        if self.drawn == key or width < 150:
            return
        self.drawn = key
        c.delete('all')

        def text(x, y, s, size, color, anchor='center', font=FONT, bold=False):
            c.create_text(
                x, y, text=s, anchor=anchor, fill=color, font=(font, size, 'bold' if bold else 'normal')
            )

        s = self.step = min((width - 64) / 9.85, (height - 125) / 10.85)
        left, top = width / 2 - 4 * s, height / 2 - 4.5 * s + 3
        x0, y0, x1, y1 = left - 0.86 * s, top - 0.84 * s, left + 8.86 * s, top + 9.84 * s
        files_order = tuple(reversed(FILES)) if self.flipped else tuple(FILES)
        self.coords = {
            f'{f}{r}': (
                left + i * s,
                top + ((r - 1) if self.flipped else (10 - r)) * s,
            )
            for i, f in enumerate(files_order)
            for r in range(1, 11)
        }
        text(x0, y0 / 2, 'CỜ TƯỚNG', 12, CREAM, 'w', bold=True)
        text(
            x1,
            y0 / 2,
            m.status + ('  ·  Chiếu' if g.check and not g.result else ''),
            13,
            GOLD,
            'e',
            bold=True,
        )
        rounded(c, x0 - 3, y0 - 1, x1 + 3, y1 + 7, 18, '#062b26')
        rounded(c, x0 - 2, y0 - 3, x1 + 2, y1 + 3, 16, '#b47543')
        rounded(c, x0, y0, x1, y1, 14, '#f3cf93')
        ink = '#784d2e'
        for i, f in enumerate(files_order):
            x = left + i * s
            text(x, top - s * 0.655, f, 10, ink, bold=True)
            text(x, top + 9.655 * s, f, 10, ink, bold=True)
            for j, k in [(0, 4), (5, 9)] if i not in (0, 8) else [(0, 9)]:
                c.create_line(x, top + j * s, x, top + k * s, fill=ink, width=1.5)
        for i in range(10):
            y = top + i * s
            rank_label = str(i + 1 if self.flipped else 10 - i)
            for x in (left - 0.65 * s, left + 8.65 * s):
                text(x, y, rank_label, 10, ink, bold=True)
            c.create_line(left, y, left + 8 * s, y, fill=ink, width=1.5)
        c.create_rectangle(left - 5, top - 5, left + 8 * s + 5, top + 9 * s + 5, outline=ink, width=2)
        for start in (0, 7):
            for a, b in ((3, 5), (5, 3)):
                c.create_line(
                    left + a * s,
                    top + start * s,
                    left + b * s,
                    top + (start + 2) * s,
                    fill=ink,
                    width=1.5,
                )
        for cell in TILES:
            if cell[1:] not in ('3', '4', '7', '8'):
                continue
            x, y = self.coords[cell]
            for u in (-1, 1):
                if not left < x + u * 4 < left + 8 * s:
                    continue
                for v in (-1, 1):
                    c.create_line(
                        x + u * 4,
                        y + v * 10,
                        x + u * 4,
                        y + v * 4,
                        x + u * 10,
                        y + v * 4,
                        fill=ink,
                        width=1.5,
                    )
        river = ((2, '漢   界'), (6, '楚   河')) if self.flipped else ((2, '楚   河'), (6, '漢   界'))
        for a, t in river:
            text(left + a * s, top + 4.5 * s, t, int(s * 0.31), '#875332', font=HAN, bold=True)
        x, y = left + 4 * s, top + 4.5 * s
        for j in (-5, 0, 5):
            c.create_line(
                x - 20,
                y + j,
                x - 10,
                y - 4 + j,
                x + 10,
                y + j + 4,
                x + 20,
                y + j,
                fill='#b4834a',
                smooth=True,
                width=1.6,
            )
        current = {cell: TILES[t] for t, cell in m.positions.items() if not cell.startswith('@')}
        last = squares(g.turns[-1].move) if g.turns else ()
        hints = offered or ((m.quiz.source,) if m.quiz else squares(m.hint) if m.hint else ())
        valid = {squares(move)[1] for move in g.legal if squares(move)[0] == self.selected}

        def disc(x, y, r, fill, outline='', width=1):
            c.create_oval(x - r, y - r, x + r, y + r, fill=fill, outline=outline, width=width)

        for cell, (x, y) in self.coords.items():
            p = current.get(cell)
            if cell in last or cell in hints:
                color = '#067363' if cell in hints else '#a65d29'
                disc(x, y, 0.48 * s, '', color, 2)
                if not p:
                    disc(x, y, 0.075 * s, color)
            if cell in valid:
                disc(x, y, 0.48 * s if p else 0.153 * s, '', '#007868', 3)
                if not p:
                    disc(x, y, 0.083 * s, '#007868')
            if not p:
                continue
            chosen = cell == self.selected
            radius = s * 0.407
            edge = RED if p.isupper() else '#172e37'
            if chosen:
                disc(x, y, radius + 4, JADE)
                y -= 3
            disc(x + 1, y + 3, radius, '#a46838')
            disc(x, y, radius, '#fff3d2', '#c2864d', 1.4)
            disc(x, y, radius * 0.861, '', edge, 1.5)
            text(x, y - 1, GLYPHS[p], int(s * 0.346), edge, font=HAN, bold=True)
        self.draw_hover()
        info = phase + '  ·  ' + str(len(m.plan)) if phase else ''
        if m.quiz:
            info = f'Đã giải {m.solved} câu   ·   Đang đố, bàn cờ giữ nguyên'
        elif self.selected:
            info = NAMES[g.board[self.selected]] + ' ' + self.selected
        if not info:
            info = 'Đỏ  ' + str(m.score['red']) + '    —    ' + str(m.score['black']) + '  Đen'
        text(x0, (y1 + height) / 2, info, 11, CREAM, 'w', bold=True)
        label = f'Nước {len(g.history)}'
        text(x1, (y1 + height) / 2, label, 10, '#b7dcd1', 'e')

    def conversation(self):
        c, m, live = self.chat, self.m, self.m.live
        lines = list(m.dialogue.lines)
        if live.origin and not live.discard and not live.shown:
            if live.input:
                lines.append(('Bạn', live.input))
            lines.append(('Mây', live.output or '…'))
        warning = (m.arm and m.arm.error) or m.feedback
        if warning:
            lines.append(('Hệ thống', warning))
        w, h = c.winfo_width(), c.winfo_height()
        key = (lines, w, h)
        if key == self.lines or w < 100:
            return
        was_at_bottom = self.lines is None or c.yview()[1] >= 0.97
        user_just_sent = len(m.dialogue.lines) > self.last_msg_count and (
            bool(m.dialogue.lines) and m.dialogue.lines[-1][0] == 'Bạn'
        )
        self.last_msg_count = len(m.dialogue.lines)
        self.lines = key
        c.delete('all')
        y = 14
        for role, line in lines:
            own, note = role == 'Bạn', role in ('Bàn cờ', 'Hệ thống')
            color = ('#ae3232' if role == 'Hệ thống' else MUTED) if note else PAPER if own else INK
            item = c.create_text(
                w // 2 if note else w - 15 if own else 15,
                y + (2 if note else 10),
                text=line,
                font=(FONT, 10 if note else 11),
                anchor='n' if note else 'ne' if own else 'nw',
                width=w - 10 if note else w * 0.78,
                fill=color,
                justify='center' if note else 'left',
            )
            a, _, b, d = c.bbox(item)
            if not note:
                rounded(c, a - 13, y, b + 13, d + 10, 15, JADE if own else LIGHT)
                c.tag_raise(item)
            y = d + (11 if note else 22)
        c.configure(scrollregion=(0, 0, w, max(h, y + 12)))
        if y <= h:
            c.yview_moveto(0)
        elif was_at_bottom or user_just_sent:
            c.yview_moveto(1)

    def update(self):
        self.window.update()
        now = monotonic()
        if self.closed or now - self.refresh < 0.04:
            return
        self.refresh = now
        m = self.m
        if m.command_version() != self.version:
            self.selected, self.version = None, m.command_version()
        prompt = self.prompt()
        if prompt != self.tip.cget('text'):
            self.tip.configure(text=prompt)
        status = 'Chơi cục bộ' if m.offline else 'Gemini Live  ·  ' + m.live.status
        if m.live.ready and m.live.audio:
            label = 'Đang nghe'
            if m.live.origin and not m.live.discard:
                if m.live.input and not m.live.output:
                    label = 'Đang nghe bạn'
                elif m.live.sound and (m.live.output or m.live.readback or m.live.automatic):
                    label = 'Mây đang nói'
                else:
                    label = 'Mây đang nghĩ'
            status = label + '  ·  Mic → Google' + ('' if m.live.sound else '  ·  Tắt loa')
        self.live_label.configure(text=status)
        self.draw()
        self.conversation()

    def quit(self):
        self.closed = True
        self.window.withdraw()
